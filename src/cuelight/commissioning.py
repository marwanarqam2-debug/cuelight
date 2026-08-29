"""New-work commissioning: briefs, milestones, tranches, premieres.

This module is the *contracting* side of new work, distinct from
literary management (scripts submitted to one house and read there):
here a **commissioner** -- a venue, company, festival, funder or
individual -- commissions an **artist** (an individual, company or
collective, optionally linked to a roster person) to create a named
work against a written brief for a fee in integer USD cents.

A **commission** moves ``proposed`` -> ``contracted`` ->
``in_development`` -> ``delivered`` -> ``premiered``, with
``cancelled`` reachable from any state before the premiere.
Contracting is the money gate: the draft **milestones** must already
sum *exactly* to the fee, so every cent of the fee is attached to a
dated deliverable before anyone is bound. Each milestone carries its
own tranche amount and moves ``pending`` -> ``submitted`` ->
``approved`` / ``rejected`` (a rejected milestone may be resubmitted;
a pending or rejected one may be ``waived`` with a reason, which
releases its tranche). Approval needs a second pair of eyes: the
approver may not be whoever submitted the milestone.

**Payments** are tranches against approved milestones only. A payment
can never exceed its milestone's unpaid remainder, so the ledger can
never overpay a milestone or, in aggregate, the fee; when every
milestone is approved and paid in full the payments sum to the fee
exactly. Waived tranches are never payable, which is how a reduced
scope settles for less than the headline fee.

The **premiere promise** names a venue and an exclusivity window.
The same work -- same artist, same title -- may be co-commissioned
for the *same* premiere venue, but it cannot be promised to two
different venues in overlapping exclusivity windows; touching windows
(one ends the day before the other starts) are fine. The premiere
itself must fall inside its window when one is set.

**Workshop readings** schedule the work in progress at a venue; a
reading protects its window for both the venue and the artist, so
neither can be double-booked, and completing one records the
audience against capacity plus an outcome note.

Reports cover the pipeline by state, overdue milestones, committed
versus approved versus paid money, and a digest. Money is integer
USD cents throughout.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, people, records, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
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

COMMISSIONER_KINDS = ("venue", "company", "funder", "festival", "individual")
ARTIST_KINDS = ("individual", "company", "collective")
PARTY_STATUSES = ("active", "inactive", "blocked")
FORMS = (
    "play",
    "musical",
    "dance",
    "opera",
    "circus",
    "spoken_word",
    "immersive",
    "other",
)
COMMISSION_STATUSES = (
    "proposed",
    "contracted",
    "in_development",
    "delivered",
    "premiered",
    "cancelled",
)
COMMISSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("contracted", "cancelled"),
    "contracted": ("in_development", "cancelled"),
    "in_development": ("delivered", "cancelled"),
    "delivered": ("premiered", "cancelled"),
    "premiered": (),
    "cancelled": (),
}
LIVE_COMMISSION_STATUSES = ("contracted", "in_development", "delivered")
MILESTONE_KINDS = ("outline", "draft", "workshop", "rehearsal_draft", "final", "other")
MILESTONE_STATES = ("pending", "submitted", "approved", "rejected", "waived")
READING_KINDS = ("workshop", "reading", "showing", "table_read")
READING_STATUSES = ("scheduled", "completed", "cancelled")
PAYMENT_METHODS = ("bank_transfer", "card", "cash", "cheque", "other")
MAX_FEE_CENTS = 100_000_000
MAX_EXCLUSIVITY_DAYS = 5 * 366


# ------------------------------------------------------------- fetchers
# Each entity has its own joined fetcher: codes of the things it points
# at travel with the row, so callers never re-query for a label.


def _commissioner_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM commissions cm"
        "   WHERE cm.commissioner_id = c.id AND cm.status <> 'cancelled')"
        "   AS commissions,"
        " (SELECT COUNT(*) FROM commissions cm"
        "   WHERE cm.commissioner_id = c.id"
        "     AND cm.status IN ('contracted', 'in_development', 'delivered'))"
        "   AS live_commissions"
        " FROM commissioners c WHERE c.code = ?",
        (clean_code(code, "commissioner code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commissioner {code} not found", code="commissioner_not_found")
    return dict(row)


def _artist_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS person_code,"
        " (SELECT COUNT(*) FROM commissions cm"
        "   WHERE cm.artist_id = a.id AND cm.status <> 'cancelled')"
        "   AS commissions,"
        " (SELECT COUNT(*) FROM commissions cm"
        "   WHERE cm.artist_id = a.id"
        "     AND cm.status IN ('contracted', 'in_development', 'delivered'))"
        "   AS live_commissions"
        " FROM commissioning_artists a"
        " LEFT JOIN people p ON p.id = a.person_id WHERE a.code = ?",
        (clean_code(code, "artist code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commissioning artist {code} not found", code="artist_not_found")
    return dict(row)


def _commission_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT cm.*, c.code AS commissioner_code, c.name AS commissioner_name,"
        " c.status AS commissioner_status, a.code AS artist_code,"
        " a.name AS artist_name, a.status AS artist_status,"
        " v.code AS premiere_venue_code, v.name AS premiere_venue_name"
        " FROM commissions cm"
        " JOIN commissioners c ON c.id = cm.commissioner_id"
        " JOIN commissioning_artists a ON a.id = cm.artist_id"
        " LEFT JOIN venues v ON v.id = cm.premiere_venue_id"
        " WHERE cm.code = ?",
        (clean_code(code, "commission code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commission {code} not found", code="commission_not_found")
    return dict(row)


def _milestone_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, cm.code AS commission_code, cm.title AS commission_title,"
        " cm.status AS commission_status, cm.fee_cents AS fee_cents,"
        " COALESCE((SELECT SUM(p.amount_cents) FROM commission_payments p"
        "   WHERE p.milestone_id = m.id), 0) AS paid_cents"
        " FROM commission_milestones m"
        " JOIN commissions cm ON cm.id = m.commission_id WHERE m.code = ?",
        (clean_code(code, "milestone code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commission milestone {code} not found", code="milestone_not_found")
    result = dict(row)
    result["paid_cents"] = int(result["paid_cents"])
    result["unpaid_cents"] = int(result["amount_cents"]) - result["paid_cents"]
    return result


def _reading_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, cm.code AS commission_code, cm.title AS commission_title,"
        " cm.status AS commission_status, a.code AS artist_code,"
        " v.code AS venue_code"
        " FROM commission_readings r"
        " JOIN commissions cm ON cm.id = r.commission_id"
        " JOIN commissioning_artists a ON a.id = cm.artist_id"
        " LEFT JOIN venues v ON v.id = r.venue_id WHERE r.code = ?",
        (clean_code(code, "reading code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"commission reading {code} not found", code="reading_not_found")
    return dict(row)


def _commission_totals(conn: sqlite3.Connection, commission_id: int) -> dict[str, int]:
    """Milestone and money tallies for one commission, exact to the cent."""
    row = conn.execute(
        "SELECT COUNT(*) AS milestones,"
        " COALESCE(SUM(state = 'approved'), 0) AS approved,"
        " COALESCE(SUM(state = 'waived'), 0) AS waived,"
        " COALESCE(SUM(state IN ('pending', 'submitted', 'rejected')), 0)"
        "   AS outstanding_milestones,"
        " COALESCE(SUM(amount_cents), 0) AS scheduled_cents,"
        " COALESCE(SUM(CASE WHEN state = 'approved'"
        "   THEN amount_cents ELSE 0 END), 0) AS approved_cents,"
        " COALESCE(SUM(CASE WHEN state = 'waived'"
        "   THEN amount_cents ELSE 0 END), 0) AS waived_cents"
        " FROM commission_milestones WHERE commission_id = ?",
        (commission_id,),
    ).fetchone()
    paid = conn.execute(
        "SELECT COALESCE(SUM(amount_cents), 0) AS paid_cents, COUNT(*) AS payments"
        " FROM commission_payments WHERE commission_id = ?",
        (commission_id,),
    ).fetchone()
    readings = conn.execute(
        "SELECT COUNT(*) AS readings,"
        " COALESCE(SUM(status = 'completed'), 0) AS completed_readings,"
        " COALESCE(SUM(status = 'scheduled'), 0) AS scheduled_readings"
        " FROM commission_readings WHERE commission_id = ?",
        (commission_id,),
    ).fetchone()
    totals = {
        key: int(row[key])
        for key in (
            "milestones",
            "approved",
            "waived",
            "outstanding_milestones",
            "scheduled_cents",
            "approved_cents",
            "waived_cents",
        )
    }
    totals["paid_cents"] = int(paid["paid_cents"])
    totals["payments"] = int(paid["payments"])
    totals.update(
        {
            key: int(readings[key])
            for key in ("readings", "completed_readings", "scheduled_readings")
        }
    )
    totals["approved_unpaid_cents"] = totals["approved_cents"] - totals["paid_cents"]
    return totals


def _check_party_can_commission(party: dict[str, Any], label: str) -> None:
    if party["status"] != "active":
        raise StateError(
            f"{label} {party['code']} is {party['status']}; no new commissions",
            code=f"{label}_not_active",
        )


def _check_premiere_conflict(
    conn: sqlite3.Connection,
    *,
    commission_id: int | None,
    artist_id: int,
    title: str,
    venue_id: int,
    starts: date,
    ends: date,
) -> None:
    """One work, one premiere venue per exclusivity window.

    Co-commissioning for the same venue is welcome; promising the
    same artist's same-titled work to a different venue whose window
    overlaps (inclusive dates) is a conflict. Cancelled commissions
    release their promise.
    """
    rows = conn.execute(
        "SELECT cm.code, v.code AS venue_code, cm.exclusivity_starts_on,"
        " cm.exclusivity_ends_on FROM commissions cm"
        " JOIN venues v ON v.id = cm.premiere_venue_id"
        " WHERE cm.artist_id = ? AND lower(cm.title) = lower(?)"
        "   AND cm.status <> 'cancelled'"
        "   AND cm.premiere_venue_id IS NOT NULL"
        "   AND cm.premiere_venue_id <> ?"
        "   AND cm.exclusivity_starts_on <= ?"
        "   AND cm.exclusivity_ends_on >= ?"
        "   AND (? IS NULL OR cm.id <> ?)",
        (
            artist_id,
            title,
            venue_id,
            ends.isoformat(),
            starts.isoformat(),
            commission_id,
            commission_id,
        ),
    ).fetchall()
    if rows:
        other = rows[0]
        raise ConflictError(
            f"work {title!r} is already promised to {other['venue_code']}"
            f" ({other['code']}, {other['exclusivity_starts_on']} to"
            f" {other['exclusivity_ends_on']}); overlapping exclusivity"
            " windows at different venues are not allowed",
            code="premiere_exclusivity_conflict",
        )


def _validate_window(starts: date, ends: date) -> None:
    if ends < starts:
        raise ValidationError(
            "exclusivity_ends_on must not be before exclusivity_starts_on",
            code="bad_exclusivity_window",
        )
    if (ends - starts).days + 1 > MAX_EXCLUSIVITY_DAYS:
        raise ValidationError(
            "exclusivity window may not exceed five years",
            code="exclusivity_too_long",
        )


# ------------------------------------------------- commissioners/artists


def create_commissioner(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    contact_email: str,
    kind: str = "venue",
    contact_name: str = "",
    home_city: str = "",
    home_country: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a commissioning organisation or individual."""
    actor = require_actor(actor)
    commissioner_code = clean_code(code, "commissioner code")
    choice(kind, COMMISSIONER_KINDS, "kind")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM commissioners WHERE code = ?", (commissioner_code,)
        ).fetchone():
            raise ConflictError(
                f"commissioner {commissioner_code} already exists", code="commissioner_exists"
            )
        cursor = conn.execute(
            "INSERT INTO commissioners (code, name, kind, contact_email,"
            " contact_name, home_city, home_country, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                commissioner_code,
                clean_text(name, "name"),
                kind,
                clean_email(contact_email, "contact_email"),
                clean_text(contact_name, "contact_name", allow_empty=True),
                clean_text(home_city, "home_city", allow_empty=True),
                clean_text(home_country, "home_country", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.commissioner_create",
            "commissioner",
            int(cursor.lastrowid or 0),
            {"code": commissioner_code, "kind": kind},
        )
    return get_commissioner(conn, commissioner_code)


def get_commissioner(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One commissioner with its commission tallies."""
    return _commissioner_record(conn, code)


def list_commissioners(
    conn: sqlite3.Connection, *, status: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    """Commissioners in name order, optionally filtered."""
    if status is not None:
        choice(status, PARTY_STATUSES, "status")
    if kind is not None:
        choice(kind, COMMISSIONER_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM commissioners {where} ORDER BY name, code", params
    ).fetchall()
    return [get_commissioner(conn, str(row["code"])) for row in rows]


def set_commissioner_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Move a commissioner between active, inactive and blocked.

    A commissioner with live (contracted, in-development or delivered)
    commissions cannot be made inactive or blocked until those
    commissions premiere or are cancelled; blocking needs a reason.
    """
    actor = require_actor(actor)
    choice(status, PARTY_STATUSES, "status")
    with mutate(conn):
        party = _commissioner_record(conn, code)
        if status == party["status"]:
            raise StateError(
                f"commissioner {party['code']} is already {status}", code="no_transition"
            )
        if status == "blocked" and not reason.strip():
            raise ValidationError("blocking a commissioner needs a reason", code="reason_required")
        if status != "active" and int(party["live_commissions"]) > 0:
            raise StateError(
                f"commissioner {party['code']} has {party['live_commissions']}"
                " live commission(s); finish or cancel them first",
                code="commissioner_has_live_commissions",
            )
        conn.execute("UPDATE commissioners SET status = ? WHERE id = ?", (status, party["id"]))
        audit.record(
            conn,
            actor,
            "commissioning.commissioner_status",
            "commissioner",
            int(party["id"]),
            {"code": party["code"], "from": party["status"], "to": status, "reason": reason},
        )
    return get_commissioner(conn, code)


def create_artist(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    contact_email: str,
    kind: str = "individual",
    person_code: str | None = None,
    home_city: str = "",
    home_country: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a commissioned artist, optionally a roster person."""
    actor = require_actor(actor)
    artist_code = clean_code(code, "artist code")
    choice(kind, ARTIST_KINDS, "kind")
    person_id: int | None = None
    with mutate(conn):
        if person_code is not None:
            person = people.get_person(conn, person_code)
            if person["status"] != "active":
                raise StateError(f"person {person['code']} is not active", code="person_not_active")
            person_id = int(person["id"])
        if conn.execute(
            "SELECT id FROM commissioning_artists WHERE code = ?", (artist_code,)
        ).fetchone():
            raise ConflictError(f"artist {artist_code} already exists", code="artist_exists")
        if (
            person_id is not None
            and conn.execute(
                "SELECT id FROM commissioning_artists WHERE person_id = ?", (person_id,)
            ).fetchone()
        ):
            raise ConflictError(
                "that person is already registered as a commissioning artist",
                code="artist_person_exists",
            )
        cursor = conn.execute(
            "INSERT INTO commissioning_artists (code, name, kind, contact_email,"
            " person_id, home_city, home_country, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                artist_code,
                clean_text(name, "name"),
                kind,
                clean_email(contact_email, "contact_email"),
                person_id,
                clean_text(home_city, "home_city", allow_empty=True),
                clean_text(home_country, "home_country", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.artist_create",
            "commissioning_artist",
            int(cursor.lastrowid or 0),
            {"code": artist_code, "kind": kind},
        )
    return get_artist(conn, artist_code)


def get_artist(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One artist with its commission tallies."""
    return _artist_record(conn, code)


def list_artists(
    conn: sqlite3.Connection, *, status: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    """Artists in name order, optionally filtered."""
    if status is not None:
        choice(status, PARTY_STATUSES, "status")
    if kind is not None:
        choice(kind, ARTIST_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM commissioning_artists {where} ORDER BY name, code", params
    ).fetchall()
    return [get_artist(conn, str(row["code"])) for row in rows]


def set_artist_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Move an artist between active, inactive and blocked.

    Mirrors the commissioner rule: live commissions block deactivation,
    and blocking needs a reason.
    """
    actor = require_actor(actor)
    choice(status, PARTY_STATUSES, "status")
    with mutate(conn):
        party = _artist_record(conn, code)
        if status == party["status"]:
            raise StateError(f"artist {party['code']} is already {status}", code="no_transition")
        if status == "blocked" and not reason.strip():
            raise ValidationError("blocking an artist needs a reason", code="reason_required")
        if status != "active" and int(party["live_commissions"]) > 0:
            raise StateError(
                f"artist {party['code']} has {party['live_commissions']}"
                " live commission(s); finish or cancel them first",
                code="artist_has_live_commissions",
            )
        conn.execute(
            "UPDATE commissioning_artists SET status = ? WHERE id = ?", (status, party["id"])
        )
        audit.record(
            conn,
            actor,
            "commissioning.artist_status",
            "commissioning_artist",
            int(party["id"]),
            {"code": party["code"], "from": party["status"], "to": status, "reason": reason},
        )
    return get_artist(conn, code)


# ------------------------------------------------------------ commissions


def create_commission(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    commissioner_code: str,
    artist_code: str,
    brief: str,
    fee_cents: int,
    proposed_on: str,
    form: str = "play",
    premiere_venue_code: str | None = None,
    exclusivity_starts_on: str | None = None,
    exclusivity_ends_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Propose a commission: one work, one brief, one fee.

    Both parties must be active. The premiere promise is optional at
    proposal time, but when a venue and window are given together the
    exclusivity conflict check runs immediately, so a double promise
    is caught before contracting rather than after.
    """
    actor = require_actor(actor)
    commission_code = clean_code(code, "commission code")
    work_title = clean_text(title, "title")
    choice(form, FORMS, "form")
    bounded_cents(fee_cents, "fee_cents", minimum=1, maximum=MAX_FEE_CENTS)
    proposed = parse_date(proposed_on, "proposed_on")
    with mutate(conn):
        commissioner = _commissioner_record(conn, commissioner_code)
        artist = _artist_record(conn, artist_code)
        _check_party_can_commission(commissioner, "commissioner")
        _check_party_can_commission(artist, "artist")
        venue_id: int | None = None
        starts: date | None = None
        ends: date | None = None
        if (exclusivity_starts_on is None) != (exclusivity_ends_on is None):
            raise ValidationError(
                "exclusivity window needs both a start and an end date",
                code="bad_exclusivity_window",
            )
        if exclusivity_starts_on is not None and premiere_venue_code is None:
            raise ValidationError(
                "an exclusivity window needs a premiere venue", code="premiere_venue_required"
            )
        if premiere_venue_code is not None:
            venue = venues.get_venue(conn, premiere_venue_code)
            if venue["status"] == "closed":
                raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
            venue_id = int(venue["id"])
        if exclusivity_starts_on is not None and exclusivity_ends_on is not None:
            starts = parse_date(exclusivity_starts_on, "exclusivity_starts_on")
            ends = parse_date(exclusivity_ends_on, "exclusivity_ends_on")
            _validate_window(starts, ends)
        if conn.execute("SELECT id FROM commissions WHERE code = ?", (commission_code,)).fetchone():
            raise ConflictError(
                f"commission {commission_code} already exists", code="commission_exists"
            )
        if conn.execute(
            "SELECT id FROM commissions WHERE artist_id = ?"
            " AND commissioner_id = ? AND lower(title) = lower(?)"
            " AND status <> 'cancelled'",
            (artist["id"], commissioner["id"], work_title),
        ).fetchone():
            raise ConflictError(
                f"{commissioner['code']} already commissions {work_title!r}"
                f" from {artist['code']}",
                code="commission_work_exists",
            )
        if venue_id is not None and starts is not None and ends is not None:
            _check_premiere_conflict(
                conn,
                commission_id=None,
                artist_id=int(artist["id"]),
                title=work_title,
                venue_id=venue_id,
                starts=starts,
                ends=ends,
            )
        cursor = conn.execute(
            "INSERT INTO commissions (code, title, commissioner_id, artist_id,"
            " brief, form, fee_cents, proposed_on, premiere_venue_id,"
            " exclusivity_starts_on, exclusivity_ends_on, created_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                commission_code,
                work_title,
                commissioner["id"],
                artist["id"],
                clean_text(brief, "brief", max_length=2000),
                form,
                fee_cents,
                proposed.isoformat(),
                venue_id,
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
                actor,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.create",
            "commission",
            int(cursor.lastrowid or 0),
            {
                "code": commission_code,
                "commissioner": commissioner["code"],
                "artist": artist["code"],
                "fee_cents": fee_cents,
            },
        )
    return get_commission(conn, commission_code)


def get_commission(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One commission with milestone, reading and money tallies."""
    commission = _commission_record(conn, code)
    commission.update(_commission_totals(conn, int(commission["id"])))
    commission["remaining_cents"] = int(commission["fee_cents"]) - commission["paid_cents"]
    commission["unscheduled_cents"] = int(commission["fee_cents"]) - commission["scheduled_cents"]
    states = conn.execute(
        "SELECT state, COUNT(*) AS n FROM commission_milestones"
        " WHERE commission_id = ? GROUP BY state",
        (commission["id"],),
    ).fetchall()
    commission["milestones_by_state"] = {str(row["state"]): int(row["n"]) for row in states}
    return commission


def list_commissions(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    commissioner_code: str | None = None,
    artist_code: str | None = None,
    form: str | None = None,
) -> list[dict[str, Any]]:
    """Commissions in proposal order, optionally filtered."""
    if status is not None:
        choice(status, COMMISSION_STATUSES, "status")
    if form is not None:
        choice(form, FORMS, "form")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("cm.status = ?")
        params.append(status)
    if commissioner_code is not None:
        clauses.append("cm.commissioner_id = ?")
        params.append(_commissioner_record(conn, commissioner_code)["id"])
    if artist_code is not None:
        clauses.append("cm.artist_id = ?")
        params.append(_artist_record(conn, artist_code)["id"])
    if form is not None:
        clauses.append("cm.form = ?")
        params.append(form)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT cm.code FROM commissions cm {where}" " ORDER BY cm.proposed_on, cm.code",
        params,
    ).fetchall()
    return [get_commission(conn, str(row["code"])) for row in rows]


def update_commission_terms(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    fee_cents: int | None = None,
    brief: str | None = None,
    form: str | None = None,
) -> dict[str, Any]:
    """Renegotiate fee, brief or form while still ``proposed``.

    The fee may never drop below the milestones already scheduled
    against it; once contracted, the terms are frozen and scope
    changes go through waiving milestones instead.
    """
    actor = require_actor(actor)
    with mutate(conn):
        commission = _commission_record(conn, code)
        if commission["status"] != "proposed":
            raise StateError(
                f"commission {commission['code']} is {commission['status']};"
                " terms are frozen once contracted",
                code="commission_terms_frozen",
            )
        updates: dict[str, Any] = {}
        if fee_cents is not None:
            bounded_cents(fee_cents, "fee_cents", minimum=1, maximum=MAX_FEE_CENTS)
            scheduled = _commission_totals(conn, int(commission["id"]))["scheduled_cents"]
            if fee_cents < scheduled:
                raise ConflictError(
                    f"fee cannot drop below the {scheduled} cents already"
                    " scheduled in milestones",
                    code="fee_below_scheduled",
                )
            updates["fee_cents"] = fee_cents
        if brief is not None:
            updates["brief"] = clean_text(brief, "brief", max_length=2000)
        if form is not None:
            updates["form"] = choice(form, FORMS, "form")
        if not updates:
            raise ValidationError("nothing to change", code="no_change_requested")
        assignments = records.assignments_sql(updates, frozenset({"brief", "fee_cents", "form"}))
        conn.execute(
            f"UPDATE commissions SET {assignments} WHERE id = ?",
            (*updates.values(), commission["id"]),
        )
        audit.record(
            conn,
            actor,
            "commissioning.terms",
            "commission",
            int(commission["id"]),
            {"code": commission["code"], **updates},
        )
    return get_commission(conn, code)


def set_premiere_promise(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    venue_code: str | None,
    exclusivity_starts_on: str | None = None,
    exclusivity_ends_on: str | None = None,
) -> dict[str, Any]:
    """Set, move or clear the premiere venue and exclusivity window.

    Passing no venue clears the promise. The conflict check runs on
    every change, and a premiered or cancelled commission's promise
    is history and cannot move.
    """
    actor = require_actor(actor)
    with mutate(conn):
        commission = _commission_record(conn, code)
        if commission["status"] in ("premiered", "cancelled"):
            raise StateError(
                f"commission {commission['code']} is {commission['status']};"
                " its premiere promise cannot change",
                code="premiere_promise_frozen",
            )
        if (exclusivity_starts_on is None) != (exclusivity_ends_on is None):
            raise ValidationError(
                "exclusivity window needs both a start and an end date",
                code="bad_exclusivity_window",
            )
        if venue_code is None and exclusivity_starts_on is not None:
            raise ValidationError(
                "an exclusivity window needs a premiere venue", code="premiere_venue_required"
            )
        venue_id: int | None = None
        starts: date | None = None
        ends: date | None = None
        if venue_code is not None:
            venue = venues.get_venue(conn, venue_code)
            if venue["status"] == "closed":
                raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
            venue_id = int(venue["id"])
        if exclusivity_starts_on is not None and exclusivity_ends_on is not None:
            starts = parse_date(exclusivity_starts_on, "exclusivity_starts_on")
            ends = parse_date(exclusivity_ends_on, "exclusivity_ends_on")
            _validate_window(starts, ends)
        if venue_id is not None and starts is not None and ends is not None:
            _check_premiere_conflict(
                conn,
                commission_id=int(commission["id"]),
                artist_id=int(commission["artist_id"]),
                title=str(commission["title"]),
                venue_id=venue_id,
                starts=starts,
                ends=ends,
            )
        conn.execute(
            "UPDATE commissions SET premiere_venue_id = ?,"
            " exclusivity_starts_on = ?, exclusivity_ends_on = ? WHERE id = ?",
            (
                venue_id,
                starts.isoformat() if starts else None,
                ends.isoformat() if ends else None,
                commission["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.premiere_promise",
            "commission",
            int(commission["id"]),
            {
                "code": commission["code"],
                "venue": venue_code,
                "exclusivity_starts_on": exclusivity_starts_on,
                "exclusivity_ends_on": exclusivity_ends_on,
            },
        )
    return get_commission(conn, code)


def transition_commission(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    reason: str = "",
    approved_by: str = "",
) -> dict[str, Any]:
    """Move a commission along its lifecycle, enforcing each gate.

    * ``contracted``: milestones exist and sum exactly to the fee,
      and the premiere promise (if any) still clears the exclusivity
      check; the date may not precede the proposal.
    * ``in_development``: not before the contract date.
    * ``delivered``: every milestone approved or waived, at least one
      approved, not before the last milestone decision.
    * ``premiered``: a premiere venue is promised, the date is not
      before delivery and falls inside the exclusivity window.
    * ``cancelled``: a reason is required; once money has been paid a
      second approver (not the actor) must sign off, and scheduled
      readings are cancelled with it.
    """
    actor = require_actor(actor)
    choice(status, COMMISSION_STATUSES, "status")
    with mutate(conn):
        commission = _commission_record(conn, code)
        current = str(commission["status"])
        if status not in COMMISSION_TRANSITIONS[current]:
            raise StateError(
                f"commission {commission['code']} is {current};" f" it cannot move to {status}",
                code="bad_commission_transition",
            )
        when = parse_date(on, "on")
        totals = _commission_totals(conn, int(commission["id"]))
        updates: dict[str, Any] = {"status": status}
        if status == "contracted":
            if when < parse_date(str(commission["proposed_on"]), "proposed_on"):
                raise ValidationError(
                    "contract date must not precede the proposal", code="contract_before_proposal"
                )
            if totals["milestones"] == 0:
                raise StateError(
                    "a commission needs at least one milestone before contracting",
                    code="no_milestones",
                )
            if totals["scheduled_cents"] != int(commission["fee_cents"]):
                raise ConflictError(
                    f"milestones schedule {totals['scheduled_cents']} of"
                    f" {commission['fee_cents']} cents; they must sum exactly"
                    " to the fee before contracting",
                    code="milestones_do_not_sum_to_fee",
                )
            updates["contracted_on"] = when.isoformat()
        elif status == "in_development":
            if when < parse_date(str(commission["contracted_on"]), "contracted_on"):
                raise ValidationError(
                    "development cannot start before the contract date",
                    code="development_before_contract",
                )
            updates["development_started_on"] = when.isoformat()
        elif status == "delivered":
            if totals["outstanding_milestones"] > 0:
                raise StateError(
                    f"{totals['outstanding_milestones']} milestone(s) are still"
                    " pending, submitted or rejected; approve or waive them first",
                    code="milestones_outstanding",
                )
            if totals["approved"] == 0:
                raise StateError(
                    "a delivered commission needs at least one approved milestone",
                    code="no_approved_milestone",
                )
            last = conn.execute(
                "SELECT MAX(decided_on) AS last FROM commission_milestones"
                " WHERE commission_id = ?",
                (commission["id"],),
            ).fetchone()
            if last["last"] is not None and when < parse_date(str(last["last"]), "decided_on"):
                raise ValidationError(
                    "delivery cannot precede the last milestone decision",
                    code="delivery_before_approval",
                )
            updates["delivered_on"] = when.isoformat()
        elif status == "premiered":
            if commission["premiere_venue_id"] is None:
                raise StateError(
                    "no premiere venue is promised for this commission",
                    code="premiere_venue_required",
                )
            if when < parse_date(str(commission["delivered_on"]), "delivered_on"):
                raise ValidationError(
                    "the premiere cannot precede delivery", code="premiere_before_delivery"
                )
            if commission["exclusivity_starts_on"] is not None:
                starts = parse_date(
                    str(commission["exclusivity_starts_on"]), "exclusivity_starts_on"
                )
                ends = parse_date(str(commission["exclusivity_ends_on"]), "exclusivity_ends_on")
                if not starts <= when <= ends:
                    raise ConflictError(
                        f"premiere {when.isoformat()} falls outside the exclusivity"
                        f" window {starts.isoformat()} to {ends.isoformat()}",
                        code="premiere_outside_window",
                    )
            updates["premiered_on"] = when.isoformat()
        elif status == "cancelled":
            if not reason.strip():
                raise ValidationError(
                    "cancelling a commission needs a reason", code="reason_required"
                )
            if totals["paid_cents"] > 0:
                approver = approved_by.strip()
                if not approver:
                    raise ValidationError(
                        "cancelling after payments needs a second approver",
                        code="approver_required",
                    )
                if approver == actor:
                    raise ValidationError(
                        "the cancelling approver must differ from the actor",
                        code="approver_must_differ",
                    )
                updates["cancel_approved_by"] = approver
            updates["cancelled_on"] = when.isoformat()
            updates["cancel_reason"] = clean_text(reason, "reason", max_length=500)
        if (
            status == "contracted"
            and commission["premiere_venue_id"] is not None
            and commission["exclusivity_starts_on"] is not None
        ):
            _check_premiere_conflict(
                conn,
                commission_id=int(commission["id"]),
                artist_id=int(commission["artist_id"]),
                title=str(commission["title"]),
                venue_id=int(commission["premiere_venue_id"]),
                starts=parse_date(
                    str(commission["exclusivity_starts_on"]), "exclusivity_starts_on"
                ),
                ends=parse_date(str(commission["exclusivity_ends_on"]), "exclusivity_ends_on"),
            )
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "cancel_approved_by",
                    "cancel_reason",
                    "cancelled_on",
                    "contracted_on",
                    "delivered_on",
                    "development_started_on",
                    "premiered_on",
                    "status",
                }
            ),
        )
        conn.execute(
            f"UPDATE commissions SET {assignments} WHERE id = ?",
            (*updates.values(), commission["id"]),
        )
        if status == "cancelled":
            conn.execute(
                "UPDATE commission_readings SET status = 'cancelled',"
                " cancel_reason = ? WHERE commission_id = ?"
                " AND status = 'scheduled'",
                (f"commission cancelled: {updates['cancel_reason']}", commission["id"]),
            )
        audit.record(
            conn,
            actor,
            "commissioning.transition",
            "commission",
            int(commission["id"]),
            {"code": commission["code"], "from": current, "to": status, "on": on},
        )
    return get_commission(conn, code)


# ------------------------------------------------------------- milestones


def add_milestone(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    commission_code: str,
    seq: int,
    title: str,
    due_on: str,
    amount_cents: int,
    kind: str = "draft",
) -> dict[str, Any]:
    """Schedule one draft milestone with its payment tranche.

    Milestones are added while the commission is proposed or
    contracted, in sequence order: due dates may not run backwards
    against neighbouring sequence numbers, and the scheduled total
    may never exceed the fee (contracting later requires equality).
    """
    actor = require_actor(actor)
    milestone_code = clean_code(code, "milestone code")
    choice(kind, MILESTONE_KINDS, "kind")
    bounded_int(seq, "seq", minimum=1, maximum=100)
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_FEE_CENTS)
    due = parse_date(due_on, "due_on")
    with mutate(conn):
        commission = _commission_record(conn, commission_code)
        if commission["status"] not in ("proposed", "contracted"):
            raise StateError(
                f"commission {commission['code']} is {commission['status']};"
                " milestones are frozen",
                code="milestones_frozen",
            )
        if conn.execute(
            "SELECT id FROM commission_milestones WHERE code = ?", (milestone_code,)
        ).fetchone():
            raise ConflictError(
                f"milestone {milestone_code} already exists", code="milestone_exists"
            )
        neighbours = conn.execute(
            "SELECT seq, due_on FROM commission_milestones" " WHERE commission_id = ? ORDER BY seq",
            (commission["id"],),
        ).fetchall()
        for row in neighbours:
            if int(row["seq"]) == seq:
                raise ConflictError(
                    f"commission {commission['code']} already has milestone" f" sequence {seq}",
                    code="milestone_seq_exists",
                )
            if int(row["seq"]) < seq and str(row["due_on"]) > due.isoformat():
                raise ValidationError(
                    "milestone due dates must not run backwards in sequence order",
                    code="milestone_due_out_of_order",
                )
            if int(row["seq"]) > seq and str(row["due_on"]) < due.isoformat():
                raise ValidationError(
                    "milestone due dates must not run backwards in sequence order",
                    code="milestone_due_out_of_order",
                )
        scheduled = _commission_totals(conn, int(commission["id"]))["scheduled_cents"]
        if scheduled + amount_cents > int(commission["fee_cents"]):
            raise ConflictError(
                f"milestones would schedule {scheduled + amount_cents} of"
                f" {commission['fee_cents']} cents; the fee is the ceiling",
                code="milestones_exceed_fee",
            )
        cursor = conn.execute(
            "INSERT INTO commission_milestones (code, commission_id, seq, title,"
            " kind, due_on, amount_cents) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                milestone_code,
                commission["id"],
                seq,
                clean_text(title, "title"),
                kind,
                due.isoformat(),
                amount_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.milestone_add",
            "commission_milestone",
            int(cursor.lastrowid or 0),
            {"code": milestone_code, "commission": commission["code"], "seq": seq},
        )
    return get_milestone(conn, milestone_code)


def get_milestone(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One milestone with its paid and unpaid tranche amounts."""
    return _milestone_record(conn, code)


def list_milestones(
    conn: sqlite3.Connection,
    *,
    commission_code: str | None = None,
    state: str | None = None,
) -> list[dict[str, Any]]:
    """Milestones by commission and sequence, optionally filtered."""
    if state is not None:
        choice(state, MILESTONE_STATES, "state")
    clauses: list[str] = []
    params: list[Any] = []
    if commission_code is not None:
        clauses.append("m.commission_id = ?")
        params.append(_commission_record(conn, commission_code)["id"])
    if state is not None:
        clauses.append("m.state = ?")
        params.append(state)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT m.code FROM commission_milestones m"
        f" JOIN commissions cm ON cm.id = m.commission_id {where}"
        " ORDER BY cm.code, m.seq",
        params,
    ).fetchall()
    return [get_milestone(conn, str(row["code"])) for row in rows]


def transition_milestone(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    state: str,
    *,
    on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Submit, approve, reject or waive one milestone.

    Submission needs a contracted or in-development commission.
    Approval and rejection decide a submission and need a second
    pair of eyes (decider differs from submitter); rejection and
    waiving need a reason. A rejected milestone may be resubmitted,
    which clears the earlier decision. Approved milestones are final:
    their tranche is payable and cannot be waived away.
    """
    actor = require_actor(actor)
    choice(state, MILESTONE_STATES, "state")
    with mutate(conn):
        milestone = _milestone_record(conn, code)
        current = str(milestone["state"])
        allowed: dict[str, tuple[str, ...]] = {
            "pending": ("submitted", "waived"),
            "submitted": ("approved", "rejected", "waived"),
            "rejected": ("submitted", "waived"),
            "approved": (),
            "waived": (),
        }
        if state not in allowed[current]:
            raise StateError(
                f"milestone {milestone['code']} is {current}; it cannot move to {state}",
                code="bad_milestone_transition",
            )
        when = parse_date(on, "on")
        updates: dict[str, Any] = {"state": state}
        if state == "submitted":
            if milestone["commission_status"] not in ("contracted", "in_development"):
                raise StateError(
                    f"commission {milestone['commission_code']} is"
                    f" {milestone['commission_status']}; milestones submit only"
                    " once contracted and before delivery",
                    code="commission_not_submittable",
                )
            updates.update(
                submitted_on=when.isoformat(),
                submitted_by=actor,
                decided_on=None,
                decided_by="",
                decision_reason="",
            )
        elif state in ("approved", "rejected"):
            if actor == milestone["submitted_by"]:
                raise ValidationError(
                    "the milestone decider must differ from its submitter",
                    code="decider_must_differ",
                )
            if when < parse_date(str(milestone["submitted_on"]), "submitted_on"):
                raise ValidationError(
                    "a milestone decision cannot precede its submission",
                    code="decision_before_submission",
                )
            if state == "rejected" and not reason.strip():
                raise ValidationError(
                    "rejecting a milestone needs a reason", code="reason_required"
                )
            updates.update(
                decided_on=when.isoformat(),
                decided_by=actor,
                decision_reason=clean_text(reason, "reason", max_length=500, allow_empty=True),
            )
        elif state == "waived":
            if milestone["commission_status"] in ("premiered", "cancelled"):
                raise StateError(
                    f"commission {milestone['commission_code']} is"
                    f" {milestone['commission_status']}; milestones are frozen",
                    code="milestones_frozen",
                )
            if not reason.strip():
                raise ValidationError("waiving a milestone needs a reason", code="reason_required")
            if int(milestone["paid_cents"]) > 0:
                raise StateError(
                    "a milestone with payments cannot be waived", code="milestone_has_payments"
                )
            updates.update(
                decided_on=when.isoformat(),
                decided_by=actor,
                decision_reason=clean_text(reason, "reason", max_length=500),
            )
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "decided_by",
                    "decided_on",
                    "decision_reason",
                    "state",
                    "submitted_by",
                    "submitted_on",
                }
            ),
        )
        conn.execute(
            f"UPDATE commission_milestones SET {assignments} WHERE id = ?",
            (*updates.values(), milestone["id"]),
        )
        audit.record(
            conn,
            actor,
            "commissioning.milestone_transition",
            "commission_milestone",
            int(milestone["id"]),
            {"code": milestone["code"], "from": current, "to": state, "on": on},
        )
    return get_milestone(conn, code)


# --------------------------------------------------------------- payments


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    milestone_code: str,
    amount_cents: int,
    paid_on: str,
    reference: str,
    method: str = "bank_transfer",
) -> dict[str, Any]:
    """Pay a tranche against an approved milestone.

    The milestone must be approved -- unapproved work is never paid --
    the amount may not exceed its unpaid remainder, the payment date
    may not precede approval, and references are unique per
    commission. Returns the commission with its updated money tallies.
    """
    actor = require_actor(actor)
    choice(method, PAYMENT_METHODS, "method")
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_FEE_CENTS)
    paid = parse_date(paid_on, "paid_on")
    payment_reference = clean_text(reference, "reference", max_length=100)
    with mutate(conn):
        milestone = _milestone_record(conn, milestone_code)
        if milestone["state"] != "approved":
            raise StateError(
                f"milestone {milestone['code']} is {milestone['state']};"
                " only approved milestones are payable",
                code="milestone_not_approved",
            )
        if milestone["commission_status"] in ("proposed", "cancelled"):
            raise StateError(
                f"commission {milestone['commission_code']} is"
                f" {milestone['commission_status']}; payments are closed",
                code="commission_payments_closed",
            )
        if paid < parse_date(str(milestone["decided_on"]), "decided_on"):
            raise ValidationError(
                "a tranche cannot be paid before its milestone was approved",
                code="payment_before_approval",
            )
        if amount_cents > int(milestone["unpaid_cents"]):
            raise ConflictError(
                f"payment of {amount_cents} exceeds the milestone's unpaid"
                f" {milestone['unpaid_cents']} cents",
                code="payment_exceeds_milestone",
            )
        if conn.execute(
            "SELECT id FROM commission_payments WHERE commission_id = ?" " AND reference = ?",
            (milestone["commission_id"], payment_reference),
        ).fetchone():
            raise ConflictError(
                f"payment reference {payment_reference!r} already exists"
                f" on {milestone['commission_code']}",
                code="payment_reference_exists",
            )
        cursor = conn.execute(
            "INSERT INTO commission_payments (commission_id, milestone_id,"
            " amount_cents, method, reference, paid_on, recorded_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                milestone["commission_id"],
                milestone["id"],
                amount_cents,
                method,
                payment_reference,
                paid.isoformat(),
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.payment",
            "commission_payment",
            int(cursor.lastrowid or 0),
            {
                "commission": milestone["commission_code"],
                "milestone": milestone["code"],
                "amount_cents": amount_cents,
                "reference": payment_reference,
            },
        )
    return get_commission(conn, str(milestone["commission_code"]))


def list_payments(conn: sqlite3.Connection, commission_code: str) -> list[dict[str, Any]]:
    """The payment ledger for one commission, in payment order."""
    commission = _commission_record(conn, commission_code)
    rows = conn.execute(
        "SELECT p.*, m.code AS milestone_code, cm.code AS commission_code"
        " FROM commission_payments p"
        " JOIN commission_milestones m ON m.id = p.milestone_id"
        " JOIN commissions cm ON cm.id = p.commission_id"
        " WHERE p.commission_id = ? ORDER BY p.paid_on, p.id",
        (commission["id"],),
    ).fetchall()
    return rows_list(rows)


# ---------------------------------------------------------------- readings


def _check_reading_conflicts(
    conn: sqlite3.Connection,
    *,
    commission: dict[str, Any],
    venue_id: int | None,
    starts: datetime,
    duration_minutes: int,
    exclude_id: int | None = None,
) -> None:
    """A reading window is protected for both venue and artist."""
    ends = starts + timedelta(minutes=duration_minutes)
    rows = conn.execute(
        "SELECT r.code, r.scheduled_at, r.duration_minutes, r.venue_id,"
        " cm.artist_id, a.code AS artist_code, v.code AS venue_code"
        " FROM commission_readings r"
        " JOIN commissions cm ON cm.id = r.commission_id"
        " JOIN commissioning_artists a ON a.id = cm.artist_id"
        " LEFT JOIN venues v ON v.id = r.venue_id"
        " WHERE r.status IN ('scheduled', 'completed')"
        "   AND (? IS NULL OR r.id <> ?)",
        (exclude_id, exclude_id),
    ).fetchall()
    for row in rows:
        other_start = parse_datetime(str(row["scheduled_at"]), "scheduled_at")
        other_end = other_start + timedelta(minutes=int(row["duration_minutes"]))
        if not (starts < other_end and other_start < ends):
            continue
        if venue_id is not None and row["venue_id"] == venue_id:
            raise ConflictError(
                f"venue {row['venue_code']} already hosts reading"
                f" {row['code']} at {row['scheduled_at']}",
                code="reading_venue_conflict",
            )
        if int(row["artist_id"]) == int(commission["artist_id"]):
            raise ConflictError(
                f"artist {row['artist_code']} already has reading"
                f" {row['code']} at {row['scheduled_at']}",
                code="reading_artist_conflict",
            )


def add_reading(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    commission_code: str,
    scheduled_at: str,
    venue_code: str | None = None,
    duration_minutes: int = 120,
    kind: str = "workshop",
    facilitator: str = "",
    audience_capacity: int = 0,
) -> dict[str, Any]:
    """Schedule a workshop reading of the work in progress.

    Readings belong to contracted, in-development or delivered
    commissions. The window conflicts if the venue or the artist
    already has a live reading overlapping it; back-to-back readings
    that merely touch are fine.
    """
    actor = require_actor(actor)
    reading_code = clean_code(code, "reading code")
    choice(kind, READING_KINDS, "kind")
    bounded_int(duration_minutes, "duration_minutes", minimum=15, maximum=720)
    bounded_int(audience_capacity, "audience_capacity", minimum=0, maximum=100_000)
    starts = parse_datetime(scheduled_at, "scheduled_at")
    with mutate(conn):
        commission = _commission_record(conn, commission_code)
        if commission["status"] not in ("contracted", "in_development", "delivered"):
            raise StateError(
                f"commission {commission['code']} is {commission['status']};"
                " readings need a contracted commission",
                code="commission_not_readable",
            )
        venue_id: int | None = None
        if venue_code is not None:
            venue = venues.get_venue(conn, venue_code)
            if venue["status"] == "closed":
                raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
            venue_id = int(venue["id"])
        if conn.execute(
            "SELECT id FROM commission_readings WHERE code = ?", (reading_code,)
        ).fetchone():
            raise ConflictError(f"reading {reading_code} already exists", code="reading_exists")
        _check_reading_conflicts(
            conn,
            commission=commission,
            venue_id=venue_id,
            starts=starts,
            duration_minutes=duration_minutes,
        )
        cursor = conn.execute(
            "INSERT INTO commission_readings (code, commission_id, venue_id,"
            " scheduled_at, duration_minutes, kind, facilitator,"
            " audience_capacity) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                reading_code,
                commission["id"],
                venue_id,
                format_datetime(starts),
                duration_minutes,
                kind,
                clean_text(facilitator, "facilitator", allow_empty=True),
                audience_capacity,
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.reading_add",
            "commission_reading",
            int(cursor.lastrowid or 0),
            {"code": reading_code, "commission": commission["code"]},
        )
    return get_reading(conn, reading_code)


def get_reading(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One workshop reading."""
    return _reading_record(conn, code)


def list_readings(
    conn: sqlite3.Connection,
    *,
    commission_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Readings in schedule order, optionally filtered."""
    if status is not None:
        choice(status, READING_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if commission_code is not None:
        clauses.append("r.commission_id = ?")
        params.append(_commission_record(conn, commission_code)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.code FROM commission_readings r {where}" " ORDER BY r.scheduled_at, r.code",
        params,
    ).fetchall()
    return [get_reading(conn, str(row["code"])) for row in rows]


def reschedule_reading(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    scheduled_at: str,
    venue_code: str | None = None,
    duration_minutes: int | None = None,
) -> dict[str, Any]:
    """Move a scheduled reading, re-validating venue/artist conflicts."""
    actor = require_actor(actor)
    with mutate(conn):
        reading = _reading_record(conn, code)
        if reading["status"] != "scheduled":
            raise StateError(
                f"reading {reading['code']} is {reading['status']}; only scheduled"
                " readings move",
                code="reading_not_scheduled",
            )
        starts = parse_datetime(scheduled_at, "scheduled_at")
        duration = (
            int(reading["duration_minutes"])
            if duration_minutes is None
            else bounded_int(duration_minutes, "duration_minutes", minimum=15, maximum=720)
        )
        venue_id = reading["venue_id"]
        if venue_code is not None:
            venue = venues.get_venue(conn, venue_code)
            if venue["status"] == "closed":
                raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
            venue_id = int(venue["id"])
        commission = _commission_record(conn, str(reading["commission_code"]))
        _check_reading_conflicts(
            conn,
            commission=commission,
            venue_id=int(venue_id) if venue_id is not None else None,
            starts=starts,
            duration_minutes=duration,
            exclude_id=int(reading["id"]),
        )
        conn.execute(
            "UPDATE commission_readings SET scheduled_at = ?, venue_id = ?,"
            " duration_minutes = ? WHERE id = ?",
            (format_datetime(starts), venue_id, duration, reading["id"]),
        )
        audit.record(
            conn,
            actor,
            "commissioning.reading_reschedule",
            "commission_reading",
            int(reading["id"]),
            {"code": reading["code"], "scheduled_at": format_datetime(starts)},
        )
    return get_reading(conn, code)


def complete_reading(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    audience_count: int,
    outcome: str,
) -> dict[str, Any]:
    """Complete a reading with its audience and outcome note."""
    actor = require_actor(actor)
    bounded_int(audience_count, "audience_count", minimum=0, maximum=100_000)
    with mutate(conn):
        reading = _reading_record(conn, code)
        if reading["status"] != "scheduled":
            raise StateError(
                f"reading {reading['code']} is {reading['status']}; only scheduled"
                " readings complete",
                code="reading_not_scheduled",
            )
        capacity = int(reading["audience_capacity"])
        if capacity > 0 and audience_count > capacity:
            raise ConflictError(
                f"audience {audience_count} exceeds the reading capacity {capacity}",
                code="audience_over_capacity",
            )
        conn.execute(
            "UPDATE commission_readings SET status = 'completed',"
            " audience_count = ?, outcome = ? WHERE id = ?",
            (
                audience_count,
                clean_text(outcome, "outcome", max_length=1000),
                reading["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "commissioning.reading_complete",
            "commission_reading",
            int(reading["id"]),
            {"code": reading["code"], "audience_count": audience_count},
        )
    return get_reading(conn, code)


def cancel_reading(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled reading, freeing venue and artist."""
    actor = require_actor(actor)
    with mutate(conn):
        reading = _reading_record(conn, code)
        if reading["status"] != "scheduled":
            raise StateError(
                f"reading {reading['code']} is {reading['status']}; only scheduled"
                " readings cancel",
                code="reading_not_scheduled",
            )
        conn.execute(
            "UPDATE commission_readings SET status = 'cancelled',"
            " cancel_reason = ? WHERE id = ?",
            (clean_text(reason, "reason", max_length=500), reading["id"]),
        )
        audit.record(
            conn,
            actor,
            "commissioning.reading_cancel",
            "commission_reading",
            int(reading["id"]),
            {"code": reading["code"], "reason": reason},
        )
    return get_reading(conn, code)


# ---------------------------------------------------------------- reports


def pipeline(conn: sqlite3.Connection) -> dict[str, Any]:
    """Commissions by state and form, with fee weight per state."""
    by_status = conn.execute(
        "SELECT status, COUNT(*) AS n, COALESCE(SUM(fee_cents), 0) AS fee_cents"
        " FROM commissions GROUP BY status"
    ).fetchall()
    by_form = conn.execute(
        "SELECT form, COUNT(*) AS n FROM commissions" " WHERE status <> 'cancelled' GROUP BY form"
    ).fetchall()
    decided = conn.execute(
        "SELECT COALESCE(SUM(status = 'premiered'), 0) AS premiered,"
        " COALESCE(SUM(status = 'cancelled'), 0) AS cancelled,"
        " COUNT(*) AS total FROM commissions"
    ).fetchone()
    return {
        "by_status": {
            str(row["status"]): {"commissions": int(row["n"]), "fee_cents": int(row["fee_cents"])}
            for row in by_status
        },
        "by_form": {str(row["form"]): int(row["n"]) for row in by_form},
        "premiered": int(decided["premiered"]),
        "cancelled": int(decided["cancelled"]),
        "total": int(decided["total"]),
    }


def overdue_milestones(conn: sqlite3.Connection, *, as_of: str) -> list[dict[str, Any]]:
    """Pending/submitted/rejected milestones past due on live commissions."""
    when = parse_date(as_of, "as_of")
    rows = conn.execute(
        "SELECT m.code, (julianday(?) - julianday(m.due_on)) AS days_overdue"
        " FROM commission_milestones m"
        " JOIN commissions cm ON cm.id = m.commission_id"
        " WHERE m.state IN ('pending', 'submitted', 'rejected')"
        "   AND cm.status IN ('contracted', 'in_development')"
        "   AND m.due_on < ? ORDER BY m.due_on, m.code",
        (when.isoformat(), when.isoformat()),
    ).fetchall()
    result = []
    for row in rows:
        milestone = get_milestone(conn, str(row["code"]))
        milestone["days_overdue"] = int(row["days_overdue"])
        result.append(milestone)
    return result


def money_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Committed versus approved versus paid, overall and per party.

    Committed money is the fee of every contracted-or-later commission
    (proposals are pipeline, not commitment); approved money is the
    tranches unlocked by milestone approval; paid is the ledger.
    """
    totals_row = conn.execute(
        "SELECT"
        " COALESCE(SUM(CASE WHEN status IN"
        "   ('contracted', 'in_development', 'delivered', 'premiered')"
        "   THEN fee_cents ELSE 0 END), 0) AS committed_cents,"
        " COALESCE(SUM(CASE WHEN status = 'proposed'"
        "   THEN fee_cents ELSE 0 END), 0) AS proposed_cents,"
        " COALESCE(SUM(CASE WHEN status = 'cancelled'"
        "   THEN fee_cents ELSE 0 END), 0) AS cancelled_cents"
        " FROM commissions"
    ).fetchone()
    milestone_row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN m.state = 'approved'"
        "   THEN m.amount_cents ELSE 0 END), 0) AS approved_cents,"
        " COALESCE(SUM(CASE WHEN m.state = 'waived'"
        "   THEN m.amount_cents ELSE 0 END), 0) AS waived_cents"
        " FROM commission_milestones m"
        " JOIN commissions cm ON cm.id = m.commission_id"
        " WHERE cm.status <> 'cancelled'"
    ).fetchone()
    paid_row = conn.execute(
        "SELECT COALESCE(SUM(p.amount_cents), 0) AS paid_cents"
        " FROM commission_payments p"
        " JOIN commissions cm ON cm.id = p.commission_id"
        " WHERE cm.status <> 'cancelled'"
    ).fetchone()
    committed = int(totals_row["committed_cents"])
    approved = int(milestone_row["approved_cents"])
    paid = int(paid_row["paid_cents"])
    per_commissioner = conn.execute(
        "SELECT c.code AS commissioner_code, c.name AS commissioner_name,"
        " COUNT(DISTINCT cm.id) AS commissions,"
        " COALESCE(SUM(CASE WHEN cm.status IN"
        "   ('contracted', 'in_development', 'delivered', 'premiered')"
        "   THEN cm.fee_cents ELSE 0 END), 0) AS committed_cents"
        " FROM commissioners c"
        " LEFT JOIN commissions cm ON cm.commissioner_id = c.id"
        " GROUP BY c.id ORDER BY c.name, c.code"
    ).fetchall()
    commissioner_rows = []
    for row in per_commissioner:
        paid_for = conn.execute(
            "SELECT COALESCE(SUM(p.amount_cents), 0) AS paid_cents"
            " FROM commission_payments p"
            " JOIN commissions cm ON cm.id = p.commission_id"
            " JOIN commissioners c ON c.id = cm.commissioner_id"
            " WHERE c.code = ? AND cm.status <> 'cancelled'",
            (row["commissioner_code"],),
        ).fetchone()
        entry = dict(row)
        entry["committed_cents"] = int(entry["committed_cents"])
        entry["paid_cents"] = int(paid_for["paid_cents"])
        entry["outstanding_cents"] = entry["committed_cents"] - entry["paid_cents"]
        commissioner_rows.append(entry)
    return {
        "committed_cents": committed,
        "proposed_cents": int(totals_row["proposed_cents"]),
        "cancelled_cents": int(totals_row["cancelled_cents"]),
        "approved_cents": approved,
        "waived_cents": int(milestone_row["waived_cents"]),
        "paid_cents": paid,
        "approved_unpaid_cents": approved - paid,
        "committed_unpaid_cents": committed - paid,
        "by_commissioner": commissioner_rows,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen commissioning position as of a date."""
    when = parse_date(as_of, "as_of")
    overdue = overdue_milestones(conn, as_of=as_of)
    upcoming = conn.execute(
        "SELECT COUNT(*) AS n FROM commission_readings"
        " WHERE status = 'scheduled' AND date(scheduled_at) >= ?"
        "   AND date(scheduled_at) <= date(?, '+30 days')",
        (when.isoformat(), when.isoformat()),
    ).fetchone()
    premieres = conn.execute(
        "SELECT COUNT(*) AS n FROM commissions"
        " WHERE status IN ('contracted', 'in_development', 'delivered')"
        "   AND exclusivity_starts_on IS NOT NULL"
        "   AND exclusivity_starts_on <= date(?, '+90 days')"
        "   AND exclusivity_ends_on >= ?",
        (when.isoformat(), when.isoformat()),
    ).fetchone()
    return {
        "as_of": when.isoformat(),
        "pipeline": pipeline(conn),
        "money": money_report(conn),
        "overdue_milestones": overdue,
        "overdue_count": len(overdue),
        "readings_next_30_days": int(upcoming["n"]),
        "premiere_windows_next_90_days": int(premieres["n"]),
    }
