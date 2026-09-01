"""Artist and company residencies: programmes, spaces, budgets.

A **residency programme** is one hosted season at one venue: it
opens for applications, selects, runs and completes, with a capacity
-- how many residencies may overlap in it at once -- and default
stipend and materials budgets in integer USD cents that each accepted
residency snapshots (and may then renegotiate, never below what is
already spent).

A **residency** is one artist's or company's application and, if
selected, stay: ``applied`` -> ``shortlisted`` -> ``offered`` ->
``accepted`` -> ``in_residence`` -> ``completed``, with ``rejected``,
``declined`` and ``withdrawn`` exits. Accepting is the allocation
gate: a **space** (studio, rehearsal room, workshop) at the
programme's venue must already be allocated, the programme's
overlapping capacity must have room, and neither the space nor the
assigned **mentor** (a roster person) may be double-booked across
overlapping accepted residencies -- dates are inclusive, so a
residency ending the day another starts in the same space is a
clash, and the day after is fine.

**Spend** is ledgered against the stipend and materials budgets
separately and can never overspend either; references are unique per
residency. **Outcome events** -- sharings, work-in-progress showings,
open studios -- are scheduled inside the residency window (or the
fortnight after it), protect their space window against other
events, and completing one records audience against capacity. A
residency cannot complete until at least one outcome event has.

Reports cover the selection pipeline, space occupancy, budget
committed versus spent, upcoming arrivals, and a digest. Money is
integer USD cents throughout.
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

PROGRAMME_STATUSES = ("draft", "open", "selecting", "running", "completed", "cancelled")
PROGRAMME_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("open", "cancelled"),
    "open": ("selecting", "cancelled"),
    "selecting": ("running", "cancelled"),
    "running": ("completed", "cancelled"),
    "completed": (),
    "cancelled": (),
}
SPACE_KINDS = ("studio", "rehearsal_room", "workshop", "office", "theatre", "other")
SPACE_STATUSES = ("active", "maintenance", "retired")
ARTIST_KINDS = ("individual", "company", "collective")
RESIDENCY_STATES = (
    "applied",
    "shortlisted",
    "offered",
    "accepted",
    "in_residence",
    "completed",
    "declined",
    "withdrawn",
    "rejected",
)
RESIDENCY_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("shortlisted", "rejected", "withdrawn"),
    "shortlisted": ("offered", "rejected", "withdrawn"),
    "offered": ("accepted", "declined", "withdrawn"),
    "accepted": ("in_residence", "withdrawn"),
    "in_residence": ("completed", "withdrawn"),
    "completed": (),
    "declined": (),
    "withdrawn": (),
    "rejected": (),
}
# States that physically occupy a space, a mentor and programme capacity.
OCCUPYING_STATES = ("accepted", "in_residence", "completed")
SPEND_CATEGORIES = ("stipend", "materials")
EVENT_KINDS = ("sharing", "work_in_progress", "open_studio", "premiere", "other")
EVENT_STATUSES = ("scheduled", "completed", "cancelled")
MAX_BUDGET_CENTS = 100_000_000


# ------------------------------------------------------------- fetchers


def _programme_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, v.code AS venue_code, v.name AS venue_name,"
        " v.status AS venue_status,"
        " (SELECT COUNT(*) FROM residencies r WHERE r.programme_id = p.id)"
        "   AS applications,"
        " (SELECT COUNT(*) FROM residencies r WHERE r.programme_id = p.id"
        "   AND r.state IN ('accepted', 'in_residence', 'completed'))"
        "   AS placed"
        " FROM residency_programmes p JOIN venues v ON v.id = p.venue_id"
        " WHERE p.code = ?",
        (clean_code(code, "programme code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"residency programme {code} not found", code="programme_not_found")
    return dict(row)


def _space_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code,"
        " (SELECT COUNT(*) FROM residencies r WHERE r.space_id = s.id"
        "   AND r.state IN ('accepted', 'in_residence')) AS live_residencies"
        " FROM residency_spaces s JOIN venues v ON v.id = s.venue_id"
        " WHERE s.code = ?",
        (clean_code(code, "space code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"residency space {code} not found", code="space_not_found")
    return dict(row)


def _residency_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, p.code AS programme_code, p.name AS programme_name,"
        " p.status AS programme_status, p.venue_id AS venue_id,"
        " v.code AS venue_code, s.code AS space_code, s.name AS space_name,"
        " m.code AS mentor_code, m.name AS mentor_name"
        " FROM residencies r"
        " JOIN residency_programmes p ON p.id = r.programme_id"
        " JOIN venues v ON v.id = p.venue_id"
        " LEFT JOIN residency_spaces s ON s.id = r.space_id"
        " LEFT JOIN people m ON m.id = r.mentor_person_id"
        " WHERE r.code = ?",
        (clean_code(code, "residency code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"residency {code} not found", code="residency_not_found")
    return dict(row)


def _event_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, r.code AS residency_code, r.artist_name,"
        " r.state AS residency_state, s.code AS space_code"
        " FROM residency_events e"
        " JOIN residencies r ON r.id = e.residency_id"
        " LEFT JOIN residency_spaces s ON s.id = e.space_id"
        " WHERE e.code = ?",
        (clean_code(code, "event code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"residency event {code} not found", code="event_not_found")
    return dict(row)


def _spend_totals(conn: sqlite3.Connection, residency_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN category = 'stipend'"
        "   THEN amount_cents ELSE 0 END), 0) AS stipend_spent_cents,"
        " COALESCE(SUM(CASE WHEN category = 'materials'"
        "   THEN amount_cents ELSE 0 END), 0) AS materials_spent_cents,"
        " COUNT(*) AS spend_entries"
        " FROM residency_spend WHERE residency_id = ?",
        (residency_id,),
    ).fetchone()
    return {
        "stipend_spent_cents": int(row["stipend_spent_cents"]),
        "materials_spent_cents": int(row["materials_spent_cents"]),
        "spend_entries": int(row["spend_entries"]),
    }


def _overlaps(a_start: date, a_end: date, b_start: date, b_end: date) -> bool:
    """Inclusive date overlap: sharing one day is a clash."""
    return a_start <= b_end and b_start <= a_end


def _check_allocation(
    conn: sqlite3.Connection,
    residency: dict[str, Any],
    *,
    space_id: int | None,
    mentor_person_id: int | None,
    check_capacity: bool,
) -> None:
    """Space, mentor and capacity conflicts for one residency window.

    Only occupying residencies (accepted, in residence, completed)
    block a space or mentor; an offered residency's tentative
    allocation is checked against them, and acceptance re-checks
    everything including the programme's overlapping capacity.
    """
    starts = parse_date(str(residency["starts_on"]), "starts_on")
    ends = parse_date(str(residency["ends_on"]), "ends_on")
    others = conn.execute(
        "SELECT r.code, r.starts_on, r.ends_on, r.space_id,"
        " r.mentor_person_id, r.programme_id, s.code AS space_code,"
        " m.code AS mentor_code"
        " FROM residencies r"
        " LEFT JOIN residency_spaces s ON s.id = r.space_id"
        " LEFT JOIN people m ON m.id = r.mentor_person_id"
        " WHERE r.id <> ? AND r.state IN ('accepted', 'in_residence', 'completed')",
        (residency["id"],),
    ).fetchall()
    overlapping_same_programme = 0
    for row in others:
        other_start = parse_date(str(row["starts_on"]), "starts_on")
        other_end = parse_date(str(row["ends_on"]), "ends_on")
        if not _overlaps(starts, ends, other_start, other_end):
            continue
        if int(row["programme_id"]) == int(residency["programme_id"]):
            overlapping_same_programme += 1
        if space_id is not None and row["space_id"] == space_id:
            raise ConflictError(
                f"space {row['space_code']} is already allocated to"
                f" {row['code']} ({row['starts_on']} to {row['ends_on']})",
                code="space_allocation_conflict",
            )
        if mentor_person_id is not None and row["mentor_person_id"] == mentor_person_id:
            raise ConflictError(
                f"mentor {row['mentor_code']} already mentors {row['code']}"
                f" ({row['starts_on']} to {row['ends_on']})",
                code="mentor_clash",
            )
    if check_capacity:
        programme = _programme_record(conn, str(residency["programme_code"]))
        if overlapping_same_programme >= int(programme["capacity"]):
            raise ConflictError(
                f"programme {programme['code']} capacity"
                f" {programme['capacity']} is full over"
                f" {residency['starts_on']} to {residency['ends_on']}",
                code="programme_capacity_full",
            )


# ------------------------------------------------------------- programmes


def create_programme(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    venue_code: str,
    capacity: int,
    starts_on: str,
    ends_on: str,
    application_deadline_on: str,
    default_stipend_cents: int = 0,
    default_materials_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register a residency programme in ``draft`` at one venue."""
    actor = require_actor(actor)
    programme_code = clean_code(code, "programme code")
    bounded_int(capacity, "capacity", minimum=1, maximum=1000)
    bounded_cents(default_stipend_cents, "default_stipend_cents", maximum=MAX_BUDGET_CENTS)
    bounded_cents(default_materials_cents, "default_materials_cents", maximum=MAX_BUDGET_CENTS)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    deadline = parse_date(application_deadline_on, "application_deadline_on")
    if ends < starts:
        raise ValidationError("ends_on must not be before starts_on", code="bad_programme_dates")
    if deadline > starts:
        raise ValidationError(
            "application_deadline_on must fall on or before starts_on",
            code="deadline_after_start",
        )
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        if conn.execute(
            "SELECT id FROM residency_programmes WHERE code = ?", (programme_code,)
        ).fetchone():
            raise ConflictError(
                f"programme {programme_code} already exists", code="programme_exists"
            )
        cursor = conn.execute(
            "INSERT INTO residency_programmes (code, name, venue_id, capacity,"
            " starts_on, ends_on, application_deadline_on,"
            " default_stipend_cents, default_materials_cents, created_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                programme_code,
                clean_text(name, "name"),
                venue["id"],
                capacity,
                starts.isoformat(),
                ends.isoformat(),
                deadline.isoformat(),
                default_stipend_cents,
                default_materials_cents,
                actor,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "residency.programme_create",
            "residency_programme",
            int(cursor.lastrowid or 0),
            {"code": programme_code, "venue": venue["code"], "capacity": capacity},
        )
    return get_programme(conn, programme_code)


def get_programme(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One programme with application tallies by state."""
    programme = _programme_record(conn, code)
    states = conn.execute(
        "SELECT state, COUNT(*) AS n FROM residencies" " WHERE programme_id = ? GROUP BY state",
        (programme["id"],),
    ).fetchall()
    programme["residencies_by_state"] = {str(row["state"]): int(row["n"]) for row in states}
    programme["programme_days"] = (
        parse_date(str(programme["ends_on"]), "ends_on")
        - parse_date(str(programme["starts_on"]), "starts_on")
    ).days + 1
    return programme


def list_programmes(
    conn: sqlite3.Connection, *, status: str | None = None, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """Programmes in date order, optionally filtered."""
    if status is not None:
        choice(status, PROGRAMME_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("p.status = ?")
        params.append(status)
    if venue_code is not None:
        clauses.append("p.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT p.code FROM residency_programmes p {where}" " ORDER BY p.starts_on, p.code",
        params,
    ).fetchall()
    return [get_programme(conn, str(row["code"])) for row in rows]


def transition_programme(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Move a programme along its lifecycle, enforcing each gate.

    Opening must happen by the application deadline; selecting starts
    at the deadline (or earlier with a reason for closing applications
    early); running needs at least one accepted residency; completing
    needs nobody still in residence; cancelling needs a reason, is
    refused while anyone is in residence, and cancels scheduled
    outcome events with it.
    """
    actor = require_actor(actor)
    choice(status, PROGRAMME_STATUSES, "status")
    with mutate(conn):
        programme = _programme_record(conn, code)
        current = str(programme["status"])
        if status not in PROGRAMME_TRANSITIONS[current]:
            raise StateError(
                f"programme {programme['code']} is {current}; it cannot move to {status}",
                code="bad_programme_transition",
            )
        when = parse_date(on, "on")
        updates: dict[str, Any] = {"status": status}
        if status == "open":
            if when > parse_date(
                str(programme["application_deadline_on"]), "application_deadline_on"
            ):
                raise ValidationError(
                    "a programme cannot open after its application deadline",
                    code="open_after_deadline",
                )
            updates["opened_on"] = when.isoformat()
        elif status == "selecting":
            deadline = parse_date(
                str(programme["application_deadline_on"]), "application_deadline_on"
            )
            if when < deadline and not reason.strip():
                raise ValidationError(
                    "closing applications before the deadline needs a reason",
                    code="reason_required",
                )
            updates["selecting_on"] = when.isoformat()
        elif status == "running":
            accepted = conn.execute(
                "SELECT COUNT(*) AS n FROM residencies WHERE programme_id = ?"
                " AND state IN ('accepted', 'in_residence')",
                (programme["id"],),
            ).fetchone()
            if int(accepted["n"]) == 0:
                raise StateError(
                    "a programme cannot run with no accepted residencies",
                    code="no_accepted_residencies",
                )
            if when > parse_date(str(programme["ends_on"]), "ends_on"):
                raise ValidationError(
                    "a programme cannot start running after it ends", code="running_after_end"
                )
            updates["running_on"] = when.isoformat()
        elif status == "completed":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM residencies WHERE programme_id = ?"
                " AND state = 'in_residence'",
                (programme["id"],),
            ).fetchone()
            if int(live["n"]) > 0:
                raise StateError(
                    f"{live['n']} residency(ies) still in residence", code="residents_present"
                )
            updates["completed_on"] = when.isoformat()
        elif status == "cancelled":
            if not reason.strip():
                raise ValidationError(
                    "cancelling a programme needs a reason", code="reason_required"
                )
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM residencies WHERE programme_id = ?"
                " AND state = 'in_residence'",
                (programme["id"],),
            ).fetchone()
            if int(live["n"]) > 0:
                raise StateError(
                    "a programme with residents in residence cannot cancel",
                    code="residents_present",
                )
            updates["cancelled_on"] = when.isoformat()
            updates["cancel_reason"] = clean_text(reason, "reason", max_length=500)
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "cancel_reason",
                    "cancelled_on",
                    "completed_on",
                    "opened_on",
                    "running_on",
                    "selecting_on",
                    "status",
                }
            ),
        )
        conn.execute(
            f"UPDATE residency_programmes SET {assignments} WHERE id = ?",
            (*updates.values(), programme["id"]),
        )
        if status == "cancelled":
            conn.execute(
                "UPDATE residency_events SET status = 'cancelled',"
                " cancel_reason = ? WHERE status = 'scheduled'"
                " AND residency_id IN"
                "   (SELECT id FROM residencies WHERE programme_id = ?)",
                (f"programme cancelled: {updates['cancel_reason']}", programme["id"]),
            )
        audit.record(
            conn,
            actor,
            "residency.programme_transition",
            "residency_programme",
            int(programme["id"]),
            {"code": programme["code"], "from": current, "to": status, "on": on},
        )
    return get_programme(conn, code)


# ------------------------------------------------------------------ spaces


def create_space(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    name: str,
    kind: str = "studio",
    capacity_people: int = 1,
    notes: str = "",
) -> dict[str, Any]:
    """Register a residency space at a venue."""
    actor = require_actor(actor)
    space_code = clean_code(code, "space code")
    choice(kind, SPACE_KINDS, "kind")
    bounded_int(capacity_people, "capacity_people", minimum=1, maximum=10_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        if conn.execute("SELECT id FROM residency_spaces WHERE code = ?", (space_code,)).fetchone():
            raise ConflictError(f"space {space_code} already exists", code="space_exists")
        cursor = conn.execute(
            "INSERT INTO residency_spaces (code, venue_id, name, kind,"
            " capacity_people, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                space_code,
                venue["id"],
                clean_text(name, "name"),
                kind,
                capacity_people,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "residency.space_create",
            "residency_space",
            int(cursor.lastrowid or 0),
            {"code": space_code, "venue": venue["code"], "kind": kind},
        )
    return get_space(conn, space_code)


def get_space(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One residency space."""
    return _space_record(conn, code)


def list_spaces(
    conn: sqlite3.Connection, *, venue_code: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """Spaces in name order, optionally filtered."""
    if status is not None:
        choice(status, SPACE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("s.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("s.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.code FROM residency_spaces s {where} ORDER BY s.name, s.code", params
    ).fetchall()
    return [get_space(conn, str(row["code"])) for row in rows]


def set_space_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Move a space between active, maintenance and retired.

    A space with live (accepted or in-residence) residencies cannot
    leave active service until they finish or withdraw.
    """
    actor = require_actor(actor)
    choice(status, SPACE_STATUSES, "status")
    with mutate(conn):
        space = _space_record(conn, code)
        if status == space["status"]:
            raise StateError(f"space {space['code']} is already {status}", code="no_transition")
        if status != "active" and int(space["live_residencies"]) > 0:
            raise StateError(
                f"space {space['code']} hosts {space['live_residencies']}"
                " live residency(ies); finish or move them first",
                code="space_has_live_residencies",
            )
        conn.execute("UPDATE residency_spaces SET status = ? WHERE id = ?", (status, space["id"]))
        audit.record(
            conn,
            actor,
            "residency.space_status",
            "residency_space",
            int(space["id"]),
            {"code": space["code"], "from": space["status"], "to": status, "reason": reason},
        )
    return get_space(conn, code)


# -------------------------------------------------------------- residencies


def apply_residency(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    programme_code: str,
    artist_name: str,
    contact_email: str,
    project_title: str,
    applied_on: str,
    starts_on: str,
    ends_on: str,
    artist_kind: str = "individual",
    stipend_cents: int | None = None,
    materials_cents: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Enter one application while its programme is open.

    The application must land on or before the deadline and the
    requested stay must sit inside the programme window. Budgets
    snapshot the programme defaults unless overridden. One live
    application per artist email and project per programme.
    """
    actor = require_actor(actor)
    residency_code = clean_code(code, "residency code")
    choice(artist_kind, ARTIST_KINDS, "artist_kind")
    applied = parse_date(applied_on, "applied_on")
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on must not be before starts_on", code="bad_residency_dates")
    with mutate(conn):
        programme = _programme_record(conn, programme_code)
        if programme["status"] != "open":
            raise StateError(
                f"programme {programme['code']} is {programme['status']};"
                " applications are not open",
                code="programme_not_open",
            )
        if applied > parse_date(
            str(programme["application_deadline_on"]), "application_deadline_on"
        ):
            raise ConflictError(
                f"applications closed on {programme['application_deadline_on']}",
                code="application_after_deadline",
            )
        if starts < parse_date(str(programme["starts_on"]), "starts_on") or ends > parse_date(
            str(programme["ends_on"]), "ends_on"
        ):
            raise ValidationError(
                "the residency stay must sit inside the programme window"
                f" {programme['starts_on']} to {programme['ends_on']}",
                code="stay_outside_programme",
            )
        stipend = (
            int(programme["default_stipend_cents"])
            if stipend_cents is None
            else bounded_cents(stipend_cents, "stipend_cents", maximum=MAX_BUDGET_CENTS)
        )
        materials = (
            int(programme["default_materials_cents"])
            if materials_cents is None
            else bounded_cents(materials_cents, "materials_cents", maximum=MAX_BUDGET_CENTS)
        )
        email = clean_email(contact_email, "contact_email")
        title = clean_text(project_title, "project_title")
        if conn.execute("SELECT id FROM residencies WHERE code = ?", (residency_code,)).fetchone():
            raise ConflictError(
                f"residency {residency_code} already exists", code="residency_exists"
            )
        if conn.execute(
            "SELECT id FROM residencies WHERE programme_id = ?"
            " AND lower(contact_email) = lower(?)"
            " AND lower(project_title) = lower(?)"
            " AND state NOT IN ('declined', 'withdrawn', 'rejected')",
            (programme["id"], email, title),
        ).fetchone():
            raise ConflictError(
                f"{email} already has a live application for {title!r}" f" in {programme['code']}",
                code="application_exists",
            )
        cursor = conn.execute(
            "INSERT INTO residencies (code, programme_id, artist_name,"
            " artist_kind, contact_email, project_title, applied_on,"
            " starts_on, ends_on, stipend_cents, materials_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                residency_code,
                programme["id"],
                clean_text(artist_name, "artist_name"),
                artist_kind,
                email,
                title,
                applied.isoformat(),
                starts.isoformat(),
                ends.isoformat(),
                stipend,
                materials,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "residency.apply",
            "residency",
            int(cursor.lastrowid or 0),
            {"code": residency_code, "programme": programme["code"]},
        )
    return get_residency(conn, residency_code)


def get_residency(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One residency with budget, spend and event tallies."""
    residency = _residency_record(conn, code)
    residency.update(_spend_totals(conn, int(residency["id"])))
    residency["stipend_remaining_cents"] = (
        int(residency["stipend_cents"]) - residency["stipend_spent_cents"]
    )
    residency["materials_remaining_cents"] = (
        int(residency["materials_cents"]) - residency["materials_spent_cents"]
    )
    residency["budget_cents"] = int(residency["stipend_cents"]) + int(residency["materials_cents"])
    residency["spent_cents"] = residency["stipend_spent_cents"] + residency["materials_spent_cents"]
    residency["stay_days"] = (
        parse_date(str(residency["ends_on"]), "ends_on")
        - parse_date(str(residency["starts_on"]), "starts_on")
    ).days + 1
    events = conn.execute(
        "SELECT COUNT(*) AS events,"
        " COALESCE(SUM(status = 'completed'), 0) AS completed_events,"
        " COALESCE(SUM(status = 'scheduled'), 0) AS scheduled_events"
        " FROM residency_events WHERE residency_id = ?",
        (residency["id"],),
    ).fetchone()
    residency["events"] = int(events["events"])
    residency["completed_events"] = int(events["completed_events"])
    residency["scheduled_events"] = int(events["scheduled_events"])
    return residency


def list_residencies(
    conn: sqlite3.Connection,
    *,
    programme_code: str | None = None,
    state: str | None = None,
    space_code: str | None = None,
    mentor_code: str | None = None,
) -> list[dict[str, Any]]:
    """Residencies in stay order, optionally filtered."""
    if state is not None:
        choice(state, RESIDENCY_STATES, "state")
    clauses: list[str] = []
    params: list[Any] = []
    if programme_code is not None:
        clauses.append("r.programme_id = ?")
        params.append(_programme_record(conn, programme_code)["id"])
    if state is not None:
        clauses.append("r.state = ?")
        params.append(state)
    if space_code is not None:
        clauses.append("r.space_id = ?")
        params.append(_space_record(conn, space_code)["id"])
    if mentor_code is not None:
        clauses.append("r.mentor_person_id = ?")
        params.append(people.get_person(conn, mentor_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.code FROM residencies r {where}" " ORDER BY r.starts_on, r.applied_on, r.code",
        params,
    ).fetchall()
    return [get_residency(conn, str(row["code"])) for row in rows]


def allocate_space(
    conn: sqlite3.Connection, actor: str, code: str, *, space_code: str
) -> dict[str, Any]:
    """Allocate (or move) the space for an offered/accepted residency.

    The space must sit at the programme's venue and be active, and
    its window must clear every occupying residency already there.
    Moving an accepted residency re-validates the same rules.
    """
    actor = require_actor(actor)
    with mutate(conn):
        residency = _residency_record(conn, code)
        if residency["state"] not in ("offered", "accepted"):
            raise StateError(
                f"residency {residency['code']} is {residency['state']};"
                " spaces allocate at offer or acceptance",
                code="residency_not_allocatable",
            )
        space = _space_record(conn, space_code)
        if int(space["venue_id"]) != int(residency["venue_id"]):
            raise ConflictError(
                f"space {space['code']} is at {space['venue_code']}, not the"
                f" programme venue {residency['venue_code']}",
                code="space_wrong_venue",
            )
        if space["status"] != "active":
            raise StateError(f"space {space['code']} is {space['status']}", code="space_not_active")
        _check_allocation(
            conn,
            residency,
            space_id=int(space["id"]),
            mentor_person_id=(
                int(residency["mentor_person_id"])
                if residency["mentor_person_id"] is not None
                else None
            ),
            check_capacity=False,
        )
        conn.execute(
            "UPDATE residencies SET space_id = ? WHERE id = ?", (space["id"], residency["id"])
        )
        audit.record(
            conn,
            actor,
            "residency.allocate_space",
            "residency",
            int(residency["id"]),
            {"code": residency["code"], "space": space["code"]},
        )
    return get_residency(conn, code)


def assign_mentor(
    conn: sqlite3.Connection, actor: str, code: str, *, mentor_code: str | None
) -> dict[str, Any]:
    """Assign or clear a mentor, checking for overlapping clashes.

    The mentor is an active roster person; they cannot mentor two
    occupying residencies whose stays overlap. Passing no mentor
    clears the assignment (offered and accepted residencies only).
    """
    actor = require_actor(actor)
    with mutate(conn):
        residency = _residency_record(conn, code)
        if residency["state"] not in ("offered", "accepted"):
            raise StateError(
                f"residency {residency['code']} is {residency['state']};"
                " mentors assign at offer or acceptance",
                code="residency_not_mentorable",
            )
        mentor_id: int | None = None
        if mentor_code is not None:
            mentor = people.get_person(conn, mentor_code)
            if mentor["status"] != "active":
                raise StateError(f"person {mentor['code']} is not active", code="person_not_active")
            mentor_id = int(mentor["id"])
        if mentor_id is not None:
            _check_allocation(
                conn,
                residency,
                space_id=(
                    int(residency["space_id"]) if residency["space_id"] is not None else None
                ),
                mentor_person_id=mentor_id,
                check_capacity=False,
            )
        conn.execute(
            "UPDATE residencies SET mentor_person_id = ? WHERE id = ?",
            (mentor_id, residency["id"]),
        )
        audit.record(
            conn,
            actor,
            "residency.assign_mentor",
            "residency",
            int(residency["id"]),
            {"code": residency["code"], "mentor": mentor_code},
        )
    return get_residency(conn, code)


def update_budget(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    stipend_cents: int | None = None,
    materials_cents: int | None = None,
) -> dict[str, Any]:
    """Renegotiate stipend/materials budgets before or after acceptance.

    A budget may never drop below what is already spent in its
    category; budgets freeze once the residency is in residence.
    """
    actor = require_actor(actor)
    with mutate(conn):
        residency = _residency_record(conn, code)
        if residency["state"] not in ("applied", "shortlisted", "offered", "accepted"):
            raise StateError(
                f"residency {residency['code']} is {residency['state']}; budgets are frozen",
                code="budget_frozen",
            )
        spent = _spend_totals(conn, int(residency["id"]))
        updates: dict[str, int] = {}
        if stipend_cents is not None:
            bounded_cents(stipend_cents, "stipend_cents", maximum=MAX_BUDGET_CENTS)
            if stipend_cents < spent["stipend_spent_cents"]:
                raise ConflictError(
                    "stipend budget cannot drop below stipend already spent",
                    code="budget_below_spent",
                )
            updates["stipend_cents"] = stipend_cents
        if materials_cents is not None:
            bounded_cents(materials_cents, "materials_cents", maximum=MAX_BUDGET_CENTS)
            if materials_cents < spent["materials_spent_cents"]:
                raise ConflictError(
                    "materials budget cannot drop below materials already spent",
                    code="budget_below_spent",
                )
            updates["materials_cents"] = materials_cents
        if not updates:
            raise ValidationError("nothing to change", code="no_change_requested")
        assignments = records.assignments_sql(
            updates, frozenset({"materials_cents", "stipend_cents"})
        )
        conn.execute(
            f"UPDATE residencies SET {assignments} WHERE id = ?",
            (*updates.values(), residency["id"]),
        )
        audit.record(
            conn,
            actor,
            "residency.budget",
            "residency",
            int(residency["id"]),
            {"code": residency["code"], **updates},
        )
    return get_residency(conn, code)


def transition_residency(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    state: str,
    *,
    on: str,
    reason: str = "",
) -> dict[str, Any]:
    """Move a residency along selection and stay, enforcing each gate.

    * ``offered``: the programme is selecting (or running).
    * ``accepted``: a space is allocated, space/mentor/capacity all
      clear over the stay.
    * ``in_residence``: the programme is running and the arrival date
      falls inside the stay.
    * ``completed``: at least one outcome event completed, not before
      arrival.
    * ``rejected`` / ``declined`` / ``withdrawn``: a reason is
      required; withdrawing cancels scheduled outcome events.
    """
    actor = require_actor(actor)
    choice(state, RESIDENCY_STATES, "state")
    with mutate(conn):
        residency = _residency_record(conn, code)
        current = str(residency["state"])
        if state not in RESIDENCY_TRANSITIONS[current]:
            raise StateError(
                f"residency {residency['code']} is {current}; it cannot move to {state}",
                code="bad_residency_transition",
            )
        when = parse_date(on, "on")
        updates: dict[str, Any] = {"state": state, "decided_on": when.isoformat()}
        if state == "offered":
            if residency["programme_status"] not in ("selecting", "running"):
                raise StateError(
                    f"programme {residency['programme_code']} is"
                    f" {residency['programme_status']}; offers need selection",
                    code="programme_not_selecting",
                )
        elif state == "accepted":
            if residency["space_id"] is None:
                raise StateError(
                    "allocate a space before accepting a residency",
                    code="space_required",
                )
        elif state == "in_residence":
            if residency["programme_status"] != "running":
                raise StateError(
                    f"programme {residency['programme_code']} is"
                    f" {residency['programme_status']}; arrivals need it running",
                    code="programme_not_running",
                )
            starts = parse_date(str(residency["starts_on"]), "starts_on")
            ends = parse_date(str(residency["ends_on"]), "ends_on")
            if not starts <= when <= ends:
                raise ValidationError(
                    f"arrival {when.isoformat()} falls outside the stay"
                    f" {starts.isoformat()} to {ends.isoformat()}",
                    code="arrival_outside_stay",
                )
            updates["arrived_on"] = when.isoformat()
        elif state == "completed":
            completed_events = get_residency(conn, code)["completed_events"]
            if int(completed_events) == 0:
                raise StateError(
                    "a residency needs a completed outcome event before completing",
                    code="no_outcome_event",
                )
            if when < parse_date(str(residency["arrived_on"]), "arrived_on"):
                raise ValidationError(
                    "completion cannot precede arrival", code="completion_before_arrival"
                )
            updates["completed_on"] = when.isoformat()
        elif state in ("rejected", "declined", "withdrawn"):
            if not reason.strip():
                raise ValidationError(f"a {state} residency needs a reason", code="reason_required")
            updates["decision_reason"] = clean_text(reason, "reason", max_length=500)
        if state == "accepted":
            _check_allocation(
                conn,
                residency,
                space_id=int(residency["space_id"]),
                mentor_person_id=(
                    int(residency["mentor_person_id"])
                    if residency["mentor_person_id"] is not None
                    else None
                ),
                check_capacity=True,
            )
        assignments = records.assignments_sql(
            updates,
            frozenset({"arrived_on", "completed_on", "decision_reason", "decided_on", "state"}),
        )
        conn.execute(
            f"UPDATE residencies SET {assignments} WHERE id = ?",
            (*updates.values(), residency["id"]),
        )
        if state == "withdrawn":
            conn.execute(
                "UPDATE residency_events SET status = 'cancelled',"
                " cancel_reason = ? WHERE residency_id = ?"
                " AND status = 'scheduled'",
                (f"residency withdrawn: {updates['decision_reason']}", residency["id"]),
            )
        audit.record(
            conn,
            actor,
            "residency.transition",
            "residency",
            int(residency["id"]),
            {"code": residency["code"], "from": current, "to": state, "on": on},
        )
    return get_residency(conn, code)


# ------------------------------------------------------------------- spend


def record_spend(
    conn: sqlite3.Connection,
    actor: str,
    *,
    residency_code: str,
    category: str,
    amount_cents: int,
    description: str,
    reference: str,
    spent_on: str,
) -> dict[str, Any]:
    """Ledger spend against the stipend or materials budget.

    Spend belongs to accepted, in-residence or completed residencies
    (final claims), may never overspend its category budget, and must
    fall within thirty days either side of the stay. References are
    unique per residency. Returns the residency with updated tallies.
    """
    actor = require_actor(actor)
    choice(category, SPEND_CATEGORIES, "category")
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=MAX_BUDGET_CENTS)
    spent = parse_date(spent_on, "spent_on")
    spend_reference = clean_text(reference, "reference", max_length=100)
    with mutate(conn):
        residency = _residency_record(conn, residency_code)
        if residency["state"] not in OCCUPYING_STATES:
            raise StateError(
                f"residency {residency['code']} is {residency['state']};"
                " spend needs an accepted residency",
                code="residency_not_spendable",
            )
        starts = parse_date(str(residency["starts_on"]), "starts_on")
        ends = parse_date(str(residency["ends_on"]), "ends_on")
        if not starts - timedelta(days=30) <= spent <= ends + timedelta(days=30):
            raise ValidationError(
                "spend must fall within thirty days of the stay",
                code="spend_outside_stay",
            )
        totals = _spend_totals(conn, int(residency["id"]))
        budget = int(residency[f"{category}_cents"])
        already = totals[f"{category}_spent_cents"]
        if already + amount_cents > budget:
            raise ConflictError(
                f"{category} spend of {already + amount_cents} would exceed"
                f" the {budget} cent budget",
                code="budget_overspend",
            )
        if conn.execute(
            "SELECT id FROM residency_spend WHERE residency_id = ? AND reference = ?",
            (residency["id"], spend_reference),
        ).fetchone():
            raise ConflictError(
                f"spend reference {spend_reference!r} already exists" f" on {residency['code']}",
                code="spend_reference_exists",
            )
        cursor = conn.execute(
            "INSERT INTO residency_spend (residency_id, category, amount_cents,"
            " description, reference, spent_on, recorded_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                residency["id"],
                category,
                amount_cents,
                clean_text(description, "description", max_length=500),
                spend_reference,
                spent.isoformat(),
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "residency.spend",
            "residency_spend",
            int(cursor.lastrowid or 0),
            {
                "residency": residency["code"],
                "category": category,
                "amount_cents": amount_cents,
                "reference": spend_reference,
            },
        )
    return get_residency(conn, residency_code)


def list_spend(conn: sqlite3.Connection, residency_code: str) -> list[dict[str, Any]]:
    """The spend ledger for one residency, in spend order."""
    residency = _residency_record(conn, residency_code)
    rows = conn.execute(
        "SELECT sp.*, r.code AS residency_code FROM residency_spend sp"
        " JOIN residencies r ON r.id = sp.residency_id"
        " WHERE sp.residency_id = ? ORDER BY sp.spent_on, sp.id",
        (residency["id"],),
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------ events


def _check_event_conflicts(
    conn: sqlite3.Connection,
    *,
    space_id: int | None,
    starts: datetime,
    duration_minutes: int,
    exclude_id: int | None = None,
) -> None:
    """An outcome event protects its space window against other events."""
    if space_id is None:
        return
    ends = starts + timedelta(minutes=duration_minutes)
    rows = conn.execute(
        "SELECT e.code, e.scheduled_at, e.duration_minutes, s.code AS space_code"
        " FROM residency_events e"
        " JOIN residency_spaces s ON s.id = e.space_id"
        " WHERE e.space_id = ? AND e.status IN ('scheduled', 'completed')"
        "   AND (? IS NULL OR e.id <> ?)",
        (space_id, exclude_id, exclude_id),
    ).fetchall()
    for row in rows:
        other_start = parse_datetime(str(row["scheduled_at"]), "scheduled_at")
        other_end = other_start + timedelta(minutes=int(row["duration_minutes"]))
        if starts < other_end and other_start < ends:
            raise ConflictError(
                f"space {row['space_code']} already hosts event"
                f" {row['code']} at {row['scheduled_at']}",
                code="event_space_conflict",
            )


def add_event(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    residency_code: str,
    title: str,
    scheduled_at: str,
    kind: str = "sharing",
    space_code: str | None = None,
    duration_minutes: int = 90,
    audience_capacity: int = 0,
) -> dict[str, Any]:
    """Schedule a sharing / work-in-progress outcome event.

    Events belong to accepted or in-residence residencies, fall
    inside the stay or the fortnight after it, and -- when a space is
    named -- that space sits at the programme venue and its window
    clears other events there. The residency's own allocated space
    is the default when none is named.
    """
    actor = require_actor(actor)
    event_code = clean_code(code, "event code")
    choice(kind, EVENT_KINDS, "kind")
    bounded_int(duration_minutes, "duration_minutes", minimum=15, maximum=720)
    bounded_int(audience_capacity, "audience_capacity", minimum=0, maximum=100_000)
    starts = parse_datetime(scheduled_at, "scheduled_at")
    with mutate(conn):
        residency = _residency_record(conn, residency_code)
        if residency["state"] not in ("accepted", "in_residence"):
            raise StateError(
                f"residency {residency['code']} is {residency['state']};"
                " outcome events need an accepted residency",
                code="residency_not_eventable",
            )
        stay_start = parse_date(str(residency["starts_on"]), "starts_on")
        stay_end = parse_date(str(residency["ends_on"]), "ends_on")
        if not stay_start <= starts.date() <= stay_end + timedelta(days=14):
            raise ValidationError(
                "an outcome event must fall inside the stay or the" " fortnight after it",
                code="event_outside_stay",
            )
        space_id: int | None = (
            int(residency["space_id"]) if residency["space_id"] is not None else None
        )
        if space_code is not None:
            space = _space_record(conn, space_code)
            if int(space["venue_id"]) != int(residency["venue_id"]):
                raise ConflictError(
                    f"space {space['code']} is at {space['venue_code']}, not the"
                    f" programme venue {residency['venue_code']}",
                    code="space_wrong_venue",
                )
            if space["status"] != "active":
                raise StateError(
                    f"space {space['code']} is {space['status']}", code="space_not_active"
                )
            space_id = int(space["id"])
        if conn.execute("SELECT id FROM residency_events WHERE code = ?", (event_code,)).fetchone():
            raise ConflictError(f"event {event_code} already exists", code="event_exists")
        _check_event_conflicts(
            conn, space_id=space_id, starts=starts, duration_minutes=duration_minutes
        )
        cursor = conn.execute(
            "INSERT INTO residency_events (code, residency_id, space_id, kind,"
            " title, scheduled_at, duration_minutes, audience_capacity)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                event_code,
                residency["id"],
                space_id,
                kind,
                clean_text(title, "title"),
                format_datetime(starts),
                duration_minutes,
                audience_capacity,
            ),
        )
        audit.record(
            conn,
            actor,
            "residency.event_add",
            "residency_event",
            int(cursor.lastrowid or 0),
            {"code": event_code, "residency": residency["code"], "kind": kind},
        )
    return get_event(conn, event_code)


def get_event(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One outcome event."""
    return _event_record(conn, code)


def list_events(
    conn: sqlite3.Connection,
    *,
    residency_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Outcome events in schedule order, optionally filtered."""
    if status is not None:
        choice(status, EVENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if residency_code is not None:
        clauses.append("e.residency_id = ?")
        params.append(_residency_record(conn, residency_code)["id"])
    if status is not None:
        clauses.append("e.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT e.code FROM residency_events e {where}" " ORDER BY e.scheduled_at, e.code",
        params,
    ).fetchall()
    return [get_event(conn, str(row["code"])) for row in rows]


def complete_event(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    audience_count: int,
    outcome: str,
) -> dict[str, Any]:
    """Complete an outcome event with audience and outcome note."""
    actor = require_actor(actor)
    bounded_int(audience_count, "audience_count", minimum=0, maximum=100_000)
    with mutate(conn):
        event = _event_record(conn, code)
        if event["status"] != "scheduled":
            raise StateError(
                f"event {event['code']} is {event['status']}; only scheduled" " events complete",
                code="event_not_scheduled",
            )
        capacity = int(event["audience_capacity"])
        if capacity > 0 and audience_count > capacity:
            raise ConflictError(
                f"audience {audience_count} exceeds the event capacity {capacity}",
                code="audience_over_capacity",
            )
        conn.execute(
            "UPDATE residency_events SET status = 'completed',"
            " audience_count = ?, outcome = ? WHERE id = ?",
            (audience_count, clean_text(outcome, "outcome", max_length=1000), event["id"]),
        )
        audit.record(
            conn,
            actor,
            "residency.event_complete",
            "residency_event",
            int(event["id"]),
            {"code": event["code"], "audience_count": audience_count},
        )
    return get_event(conn, code)


def cancel_event(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Cancel a scheduled outcome event, freeing its space window."""
    actor = require_actor(actor)
    with mutate(conn):
        event = _event_record(conn, code)
        if event["status"] != "scheduled":
            raise StateError(
                f"event {event['code']} is {event['status']}; only scheduled" " events cancel",
                code="event_not_scheduled",
            )
        conn.execute(
            "UPDATE residency_events SET status = 'cancelled'," " cancel_reason = ? WHERE id = ?",
            (clean_text(reason, "reason", max_length=500), event["id"]),
        )
        audit.record(
            conn,
            actor,
            "residency.event_cancel",
            "residency_event",
            int(event["id"]),
            {"code": event["code"], "reason": reason},
        )
    return get_event(conn, code)


# ----------------------------------------------------------------- reports


def pipeline(conn: sqlite3.Connection, programme_code: str) -> dict[str, Any]:
    """Selection pipeline for one programme, with acceptance rate."""
    programme = get_programme(conn, programme_code)
    by_state = programme["residencies_by_state"]
    decided = sum(
        int(by_state.get(state, 0))
        for state in ("accepted", "in_residence", "completed", "rejected", "declined")
    )
    placed = sum(int(by_state.get(state, 0)) for state in ("accepted", "in_residence", "completed"))
    return {
        "programme_code": programme["code"],
        "status": programme["status"],
        "capacity": programme["capacity"],
        "by_state": by_state,
        "applications": programme["applications"],
        "placed": placed,
        "acceptance_rate_bp": (placed * 10_000 // decided) if decided else 0,
    }


def occupancy(conn: sqlite3.Connection, programme_code: str) -> list[dict[str, Any]]:
    """Booked days per space at the programme's venue.

    Booked days sum the stays of occupying residencies allocated to
    each space within this programme; occupancy is booked days over
    the programme window in basis points. Empty spaces appear at zero.
    """
    programme = get_programme(conn, programme_code)
    window_days = int(programme["programme_days"])
    rows = conn.execute(
        "SELECT s.code AS space_code, s.name AS space_name, s.kind, s.status,"
        " COUNT(r.id) AS residencies,"
        " COALESCE(SUM(julianday(r.ends_on) - julianday(r.starts_on) + 1), 0)"
        "   AS booked_days"
        " FROM residency_spaces s"
        " LEFT JOIN residencies r ON r.space_id = s.id"
        "   AND r.programme_id = ?"
        "   AND r.state IN ('accepted', 'in_residence', 'completed')"
        " WHERE s.venue_id = ?"
        " GROUP BY s.id ORDER BY s.name, s.code",
        (programme["id"], programme["venue_id"]),
    ).fetchall()
    result = []
    for row in rows:
        entry = dict(row)
        entry["residencies"] = int(entry["residencies"])
        entry["booked_days"] = int(entry["booked_days"])
        entry["window_days"] = window_days
        entry["occupancy_bp"] = entry["booked_days"] * 10_000 // window_days if window_days else 0
        result.append(entry)
    return result


def budget_report(conn: sqlite3.Connection, *, programme_code: str | None = None) -> dict[str, Any]:
    """Budget committed versus spent, overall and per residency.

    Committed money is the stipend plus materials of occupying
    residencies (accepted or later); offered budgets are pipeline,
    not commitment.
    """
    clause = ""
    params: list[Any] = []
    if programme_code is not None:
        clause = " AND r.programme_id = ?"
        params.append(_programme_record(conn, programme_code)["id"])
    rows = conn.execute(
        "SELECT r.code FROM residencies r"
        " WHERE r.state IN ('accepted', 'in_residence', 'completed')"
        f"{clause} ORDER BY r.starts_on, r.code",
        params,
    ).fetchall()
    per_residency = []
    committed = stipend_committed = materials_committed = 0
    spent = stipend_spent = materials_spent = 0
    for row in rows:
        residency = get_residency(conn, str(row["code"]))
        committed += int(residency["budget_cents"])
        stipend_committed += int(residency["stipend_cents"])
        materials_committed += int(residency["materials_cents"])
        spent += int(residency["spent_cents"])
        stipend_spent += int(residency["stipend_spent_cents"])
        materials_spent += int(residency["materials_spent_cents"])
        per_residency.append(
            {
                "residency_code": residency["code"],
                "artist_name": residency["artist_name"],
                "state": residency["state"],
                "budget_cents": residency["budget_cents"],
                "spent_cents": residency["spent_cents"],
                "remaining_cents": int(residency["budget_cents"]) - int(residency["spent_cents"]),
            }
        )
    offered = conn.execute(
        "SELECT COALESCE(SUM(stipend_cents + materials_cents), 0) AS offered_cents"
        " FROM residencies r WHERE r.state = 'offered'"
        + clause.replace("r.programme_id", "programme_id"),
        params,
    ).fetchone()
    return {
        "programme_code": programme_code,
        "committed_cents": committed,
        "stipend_committed_cents": stipend_committed,
        "materials_committed_cents": materials_committed,
        "spent_cents": spent,
        "stipend_spent_cents": stipend_spent,
        "materials_spent_cents": materials_spent,
        "remaining_cents": committed - spent,
        "offered_cents": int(offered["offered_cents"]),
        "by_residency": per_residency,
    }


def upcoming_arrivals(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> list[dict[str, Any]]:
    """Accepted residencies arriving within the window from ``as_of``."""
    when = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=366)
    horizon = when + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT code FROM residencies WHERE state = 'accepted'"
        " AND starts_on >= ? AND starts_on <= ?"
        " ORDER BY starts_on, code",
        (when.isoformat(), horizon.isoformat()),
    ).fetchall()
    result = []
    for row in rows:
        residency = get_residency(conn, str(row["code"]))
        residency["days_until_arrival"] = (
            parse_date(str(residency["starts_on"]), "starts_on") - when
        ).days
        result.append(residency)
    return result


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen residency position as of a date.

    Overdue completions -- residents still in residence past their
    stay end -- are the digest's alarm.
    """
    when = parse_date(as_of, "as_of")
    overdue_rows = conn.execute(
        "SELECT code, (julianday(?) - julianday(ends_on)) AS days_overdue"
        " FROM residencies WHERE state = 'in_residence' AND ends_on < ?"
        " ORDER BY ends_on, code",
        (when.isoformat(), when.isoformat()),
    ).fetchall()
    overdue = []
    for row in overdue_rows:
        residency = get_residency(conn, str(row["code"]))
        residency["days_overdue"] = int(row["days_overdue"])
        overdue.append(residency)
    programmes = conn.execute(
        "SELECT status, COUNT(*) AS n FROM residency_programmes GROUP BY status"
    ).fetchall()
    events = conn.execute(
        "SELECT COUNT(*) AS n FROM residency_events"
        " WHERE status = 'scheduled' AND date(scheduled_at) >= ?"
        "   AND date(scheduled_at) <= date(?, '+30 days')",
        (when.isoformat(), when.isoformat()),
    ).fetchone()
    return {
        "as_of": when.isoformat(),
        "programmes_by_status": {str(row["status"]): int(row["n"]) for row in programmes},
        "budget": budget_report(conn),
        "arrivals_next_30_days": upcoming_arrivals(conn, as_of=as_of),
        "overdue_completions": overdue,
        "overdue_count": len(overdue),
        "events_next_30_days": int(events["n"]),
    }
