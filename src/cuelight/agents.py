"""Artist agents and commissions: representation, engagements, statements.

An **agency** employs **agents**; an agent signs a **representation
agreement** with an artist (a person on the roster) for a scope --
stage, screen, voice, or all three -- at a commission rate in basis
points, with optional VAT on the commission and tax withholding
against it, also in basis points. An exclusive agreement may not
overlap another exclusive agreement for the same artist in an
overlapping scope: ``all`` collides with everything, and two
single scopes collide only with themselves.

An **engagement** booked through an agreement snapshots the money
at booking time, in integer cents, each step rounded half up:
commission on the fee, VAT on the commission, withholding on the
commission; the agency is owed commission + VAT - withholding and
the artist nets fee - commission. The engagement's scope must sit
inside the agreement's, and the booking must fall inside the
agreement's term. **Termination** ends new bookings from the
termination date, but engagements booked before it still earn
commission when they play afterwards -- the run-off -- provided
they start inside the agreement's run-off window; those are flagged
as run-off on the record.

**Commission statements** aggregate one agency's completed,
not-yet-statemented engagements booked in a period. A second person
issues a statement (never its creator); payments land against an
issued statement until it is paid in full, never beyond. Cancelling
an engagement on a draft statement pulls its line and re-totals the
draft; once issued, the statement is the record and the engagement
is locked.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    apply_bp,
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_email,
    clean_text,
    parse_date,
    require_actor,
)

AGENCY_STATUSES = ("active", "suspended", "closed")
AGENT_STATUSES = ("active", "suspended", "left")
SCOPES = ("stage", "screen", "voice", "all")
ENGAGEMENT_SCOPES = ("stage", "screen", "voice")
AGREEMENT_STATUSES = ("active", "terminated")
ENGAGEMENT_STATUSES = ("booked", "completed", "cancelled")
STATEMENT_STATUSES = ("draft", "issued", "paid", "void")
PAYMENT_METHODS = ("transfer", "cheque", "cash", "other")


def scopes_overlap(first: str, second: str) -> bool:
    """Whether two representation scopes can cover the same work."""
    return first == "all" or second == "all" or first == second


def commission_breakdown(
    fee_cents: int, commission_bp: int, vat_bp: int, withholding_bp: int
) -> dict[str, int]:
    """The exact money split for one engagement, in integer cents.

    Commission is the fee at the commission rate; VAT and
    withholding are each charged on the commission (not the fee);
    every step rounds half up via :func:`apply_bp`.
    """
    commission = apply_bp(fee_cents, commission_bp)
    vat = apply_bp(commission, vat_bp)
    withholding = apply_bp(commission, withholding_bp)
    return {
        "fee_cents": fee_cents,
        "commission_cents": commission,
        "vat_cents": vat,
        "withholding_cents": withholding,
        "total_due_cents": commission + vat - withholding,
        "artist_net_cents": fee_cents - commission,
    }


# ----------------------------------------------------------------- fetchers


def _agency_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM artist_agencies WHERE code = ?",
        (clean_code(code, "agency code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"agency {code} not found", code="agency_not_found")
    return dict(row)


def _agent_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, ag.code AS agency_code, ag.name AS agency_name,"
        " ag.status AS agency_status FROM artist_agents a"
        " JOIN artist_agencies ag ON ag.id = a.agency_id WHERE a.code = ?",
        (clean_code(code, "agent code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"agent {code} not found", code="agent_not_found")
    return dict(row)


def _agreement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, a.code AS agent_code, a.name AS agent_name,"
        " a.status AS agent_status, ag.id AS agency_id,"
        " ag.code AS agency_code, ag.status AS agency_status,"
        " p.code AS artist_code, p.name AS artist_name"
        " FROM representation_agreements r"
        " JOIN artist_agents a ON a.id = r.agent_id"
        " JOIN artist_agencies ag ON ag.id = a.agency_id"
        " JOIN people p ON p.id = r.person_id WHERE r.code = ?",
        (clean_code(code, "agreement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"agreement {code} not found", code="agreement_not_found")
    return dict(row)


def _engagement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT e.*, r.code AS agreement_code, r.scope AS agreement_scope,"
        " a.code AS agent_code, ag.code AS agency_code,"
        " p.code AS artist_code, p.name AS artist_name,"
        " (SELECT s.code FROM commission_statement_lines l"
        "   JOIN commission_statements s ON s.id = l.statement_id"
        "   WHERE l.engagement_id = e.id) AS statement_code,"
        " (SELECT s.status FROM commission_statement_lines l"
        "   JOIN commission_statements s ON s.id = l.statement_id"
        "   WHERE l.engagement_id = e.id) AS statement_status"
        " FROM agent_engagements e"
        " JOIN representation_agreements r ON r.id = e.agreement_id"
        " JOIN artist_agents a ON a.id = r.agent_id"
        " JOIN artist_agencies ag ON ag.id = a.agency_id"
        " JOIN people p ON p.id = r.person_id WHERE e.code = ?",
        (clean_code(code, "engagement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"engagement {code} not found", code="engagement_not_found")
    return dict(row)


def _statement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, ag.code AS agency_code, ag.name AS agency_name,"
        " (SELECT COUNT(*) FROM commission_statement_lines l"
        "   WHERE l.statement_id = s.id) AS line_count"
        " FROM commission_statements s"
        " JOIN artist_agencies ag ON ag.id = s.agency_id WHERE s.code = ?",
        (clean_code(code, "statement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"statement {code} not found", code="statement_not_found")
    return dict(row)


# ----------------------------------------------------------------- agencies


def add_agency(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    contact_email: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register one artist agency."""
    actor = require_actor(actor)
    agency_code = clean_code(code, "agency code")
    email = clean_email(contact_email, "contact_email") if contact_email else ""
    with mutate(conn):
        if conn.execute("SELECT id FROM artist_agencies WHERE code = ?", (agency_code,)).fetchone():
            raise ConflictError(f"agency {agency_code} already exists", code="agency_exists")
        cursor = conn.execute(
            "INSERT INTO artist_agencies (code, name, contact_email, notes)" " VALUES (?, ?, ?, ?)",
            (
                agency_code,
                clean_text(name, "name"),
                email,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "agents.agency_add",
            "artist_agency",
            int(cursor.lastrowid or 0),
            {"code": agency_code},
        )
    return get_agency(conn, agency_code)


def get_agency(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One agency with its roster and outstanding commission."""
    agency = _agency_record(conn, code)
    row = conn.execute(
        "SELECT (SELECT COUNT(*) FROM artist_agents WHERE agency_id = ?)"
        " AS agents,"
        " (SELECT COUNT(*) FROM representation_agreements r"
        "   JOIN artist_agents a ON a.id = r.agent_id"
        "   WHERE a.agency_id = ? AND r.status = 'active') AS live_agreements,"
        " (SELECT COALESCE(SUM(total_due_cents - paid_cents), 0)"
        "   FROM commission_statements"
        "   WHERE agency_id = ? AND status = 'issued') AS outstanding_cents",
        (agency["id"], agency["id"], agency["id"]),
    ).fetchone()
    agency["agents"] = int(row["agents"])
    agency["live_agreements"] = int(row["live_agreements"])
    agency["outstanding_cents"] = int(row["outstanding_cents"])
    return agency


def list_agencies(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Agencies by name, optionally filtered by status."""
    if status is not None:
        choice(status, AGENCY_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM artist_agencies {where} ORDER BY name, code", params
    ).fetchall()
    return [get_agency(conn, str(row["code"])) for row in rows]


def set_agency_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Suspend, reactivate or close an agency (closing is final)."""
    actor = require_actor(actor)
    choice(status, AGENCY_STATUSES, "status")
    with mutate(conn):
        agency = _agency_record(conn, code)
        if agency["status"] == "closed" and status != "closed":
            raise StateError(f"agency {agency['code']} is closed", code="agency_closed")
        if status == agency["status"]:
            raise StateError(f"agency {agency['code']} is already {status}", code="no_transition")
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status in ("suspended", "closed") and not clean_reason:
            raise ValidationError(
                f"marking an agency {status} needs a reason", code="reason_required"
            )
        if status == "closed":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM representation_agreements r"
                " JOIN artist_agents a ON a.id = r.agent_id"
                " WHERE a.agency_id = ? AND r.status = 'active'",
                (agency["id"],),
            ).fetchone()
            if int(live["n"]) > 0:
                raise StateError(
                    f"agency {agency['code']} still has {live['n']} live"
                    " agreement(s); terminate them first",
                    code="agency_has_agreements",
                )
        conn.execute(
            "UPDATE artist_agencies SET status = ?, status_reason = ? WHERE id = ?",
            (status, clean_reason if status != "active" else "", agency["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.agency_status",
            "artist_agency",
            int(agency["id"]),
            {"code": agency["code"], "from": agency["status"], "to": status},
        )
    return get_agency(conn, code)


# ------------------------------------------------------------------- agents


def add_agent(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    agency_code: str,
    name: str,
    email: str,
    notes: str = "",
) -> dict[str, Any]:
    """Register one agent under an agency."""
    actor = require_actor(actor)
    agent_code = clean_code(code, "agent code")
    clean = clean_email(email)
    with mutate(conn):
        agency = _agency_record(conn, agency_code)
        if agency["status"] == "closed":
            raise StateError(f"agency {agency['code']} is closed", code="agency_closed")
        if conn.execute("SELECT id FROM artist_agents WHERE code = ?", (agent_code,)).fetchone():
            raise ConflictError(f"agent {agent_code} already exists", code="agent_exists")
        if conn.execute("SELECT id FROM artist_agents WHERE email = ?", (clean,)).fetchone():
            raise ConflictError(f"email {clean} is already registered", code="email_exists")
        cursor = conn.execute(
            "INSERT INTO artist_agents (code, agency_id, name, email, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                agent_code,
                agency["id"],
                clean_text(name, "name"),
                clean,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "agents.agent_add",
            "artist_agent",
            int(cursor.lastrowid or 0),
            {"code": agent_code, "agency": agency["code"]},
        )
    return get_agent(conn, agent_code)


def get_agent(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One agent with their live roster size and lifetime commission."""
    agent = _agent_record(conn, code)
    row = conn.execute(
        "SELECT (SELECT COUNT(*) FROM representation_agreements"
        "   WHERE agent_id = ? AND status = 'active') AS live_agreements,"
        " (SELECT COALESCE(SUM(e.commission_cents), 0) FROM agent_engagements e"
        "   JOIN representation_agreements r ON r.id = e.agreement_id"
        "   WHERE r.agent_id = ? AND e.status != 'cancelled')"
        "   AS commission_cents",
        (agent["id"], agent["id"]),
    ).fetchone()
    agent["live_agreements"] = int(row["live_agreements"])
    agent["commission_cents"] = int(row["commission_cents"])
    return agent


def list_agents(
    conn: sqlite3.Connection,
    *,
    agency_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Agents by agency and name, optionally filtered."""
    if status is not None:
        choice(status, AGENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if agency_code is not None:
        clauses.append("agency_id = ?")
        params.append(_agency_record(conn, agency_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM artist_agents {where} ORDER BY name, code", params
    ).fetchall()
    return [get_agent(conn, str(row["code"])) for row in rows]


def set_agent_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate or mark an agent as left."""
    actor = require_actor(actor)
    choice(status, AGENT_STATUSES, "status")
    with mutate(conn):
        agent = _agent_record(conn, code)
        if agent["status"] == "left" and status != "left":
            raise StateError(
                f"{agent['code']} has left; register them afresh to return",
                code="agent_left",
            )
        if status == agent["status"]:
            raise StateError(f"{agent['code']} is already {status}", code="no_transition")
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status in ("suspended", "left") and not clean_reason:
            raise ValidationError(
                f"marking an agent {status} needs a reason", code="reason_required"
            )
        conn.execute(
            "UPDATE artist_agents SET status = ?, status_reason = ? WHERE id = ?",
            (status, clean_reason if status != "active" else "", agent["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.agent_status",
            "artist_agent",
            int(agent["id"]),
            {"code": agent["code"], "from": agent["status"], "to": status},
        )
    return get_agent(conn, code)


# --------------------------------------------------------------- agreements


def _dates_overlap(a_start: date, a_end: date | None, b_start: date, b_end: date | None) -> bool:
    far = date(9999, 12, 31)
    return a_start <= (b_end or far) and b_start <= (a_end or far)


def add_agreement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    agent_code: str,
    artist_code: str,
    scope: str,
    commission_bp: int,
    starts_on: str,
    ends_on: str | None = None,
    exclusive: bool = True,
    vat_bp: int = 0,
    withholding_bp: int = 0,
    runoff_days: int = 180,
    notes: str = "",
) -> dict[str, Any]:
    """Sign a representation agreement, checking exclusivity conflicts."""
    actor = require_actor(actor)
    agreement_code = clean_code(code, "agreement code")
    choice(scope, SCOPES, "scope")
    bounded_int(commission_bp, "commission_bp", minimum=1, maximum=5_000)
    bounded_int(vat_bp, "vat_bp", minimum=0, maximum=10_000)
    bounded_int(withholding_bp, "withholding_bp", minimum=0, maximum=10_000)
    bounded_int(runoff_days, "runoff_days", minimum=0, maximum=3_650)
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on") if ends_on else None
    if ends is not None and ends < starts:
        raise ValidationError("ends_on must not precede starts_on", code="bad_agreement_dates")
    with mutate(conn):
        agent = _agent_record(conn, agent_code)
        if agent["status"] != "active":
            raise StateError(f"agent {agent['code']} is {agent['status']}", code="agent_not_active")
        if agent["agency_status"] != "active":
            raise StateError(
                f"agency {agent['agency_code']} is {agent['agency_status']}",
                code="agency_not_active",
            )
        artist = people.get_person(conn, artist_code)
        if artist["status"] != "active":
            raise StateError(
                f"artist {artist['code']} is {artist['status']}", code="artist_not_active"
            )
        if conn.execute(
            "SELECT id FROM representation_agreements WHERE code = ?",
            (agreement_code,),
        ).fetchone():
            raise ConflictError(
                f"agreement {agreement_code} already exists", code="agreement_exists"
            )
        if exclusive:
            rows = conn.execute(
                "SELECT r.code, r.scope, r.starts_on, r.ends_on,"
                " r.terminated_on, a.code AS agent_code"
                " FROM representation_agreements r"
                " JOIN artist_agents a ON a.id = r.agent_id"
                " WHERE r.person_id = ? AND r.exclusive = 1",
                (artist["id"],),
            ).fetchall()
            for row in rows:
                if not scopes_overlap(scope, str(row["scope"])):
                    continue
                other_end = row["terminated_on"] or row["ends_on"]
                if _dates_overlap(
                    starts,
                    ends,
                    parse_date(str(row["starts_on"]), "starts_on"),
                    parse_date(str(other_end), "ends_on") if other_end else None,
                ):
                    raise ConflictError(
                        f"{artist['code']} is already exclusively represented"
                        f" for {row['scope']} by {row['agent_code']}"
                        f" ({row['code']}, {row['starts_on']} to"
                        f" {other_end or 'open-ended'})",
                        code="exclusivity_conflict",
                    )
        cursor = conn.execute(
            "INSERT INTO representation_agreements (code, agent_id, person_id,"
            " scope, exclusive, commission_bp, vat_bp, withholding_bp,"
            " starts_on, ends_on, runoff_days, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                agreement_code,
                agent["id"],
                artist["id"],
                scope,
                int(exclusive),
                commission_bp,
                vat_bp,
                withholding_bp,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                runoff_days,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "agents.agreement_add",
            "representation_agreement",
            int(cursor.lastrowid or 0),
            {
                "code": agreement_code,
                "agent": agent["code"],
                "artist": artist["code"],
                "scope": scope,
                "commission_bp": commission_bp,
            },
        )
    return get_agreement(conn, agreement_code)


def _agreement_view(
    conn: sqlite3.Connection, agreement: dict[str, Any], as_of: date | None
) -> dict[str, Any]:
    agreement["exclusive"] = bool(agreement["exclusive"])
    row = conn.execute(
        "SELECT COUNT(*) AS engagements,"
        " COALESCE(SUM(CASE WHEN status != 'cancelled'"
        "   THEN fee_cents END), 0) AS fee_cents,"
        " COALESCE(SUM(CASE WHEN status != 'cancelled'"
        "   THEN commission_cents END), 0) AS commission_cents,"
        " COALESCE(SUM(CASE WHEN status != 'cancelled' AND runoff = 1"
        "   THEN commission_cents END), 0) AS runoff_commission_cents"
        " FROM agent_engagements WHERE agreement_id = ?",
        (agreement["id"],),
    ).fetchone()
    agreement["engagements"] = int(row["engagements"])
    agreement["fee_cents"] = int(row["fee_cents"])
    agreement["commission_cents"] = int(row["commission_cents"])
    agreement["runoff_commission_cents"] = int(row["runoff_commission_cents"])
    if as_of is not None:
        starts = parse_date(str(agreement["starts_on"]), "starts_on")
        ends = agreement["terminated_on"] or agreement["ends_on"]
        agreement["in_force"] = (
            agreement["status"] == "active"
            and starts <= as_of
            and (ends is None or parse_date(str(ends), "ends_on") >= as_of)
        )
        if agreement["ends_on"]:
            agreement["days_left"] = (parse_date(str(agreement["ends_on"]), "ends_on") - as_of).days
    return agreement


def get_agreement(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """One agreement with its engagement totals."""
    return _agreement_view(
        conn,
        _agreement_record(conn, code),
        parse_date(as_of, "as_of") if as_of else None,
    )


def list_agreements(
    conn: sqlite3.Connection,
    *,
    agent_code: str | None = None,
    artist_code: str | None = None,
    agency_code: str | None = None,
    scope: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Agreements in start order, optionally filtered."""
    if scope is not None:
        choice(scope, SCOPES, "scope")
    if status is not None:
        choice(status, AGREEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if agent_code is not None:
        clauses.append("r.agent_id = ?")
        params.append(_agent_record(conn, agent_code)["id"])
    if artist_code is not None:
        clauses.append("r.person_id = ?")
        params.append(people.get_person(conn, artist_code)["id"])
    if agency_code is not None:
        clauses.append("a.agency_id = ?")
        params.append(_agency_record(conn, agency_code)["id"])
    if scope is not None:
        clauses.append("r.scope = ?")
        params.append(scope)
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT r.code FROM representation_agreements r"
        " JOIN artist_agents a ON a.id = r.agent_id"
        f" {where} ORDER BY r.starts_on, r.code",
        params,
    ).fetchall()
    return [get_agreement(conn, str(row["code"]), as_of=as_of) for row in rows]


def terminate_agreement(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Terminate an agreement; booked work runs off, new bookings stop."""
    actor = require_actor(actor)
    terminated = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        agreement = _agreement_record(conn, code)
        if agreement["status"] != "active":
            raise StateError(
                f"agreement {agreement['code']} is {agreement['status']}",
                code="bad_agreement_transition",
            )
        if terminated < parse_date(str(agreement["starts_on"]), "starts_on"):
            raise ValidationError(
                "an agreement cannot terminate before it starts", code="bad_termination_date"
            )
        conn.execute(
            "UPDATE representation_agreements SET status = 'terminated',"
            " terminated_on = ?, termination_reason = ? WHERE id = ?",
            (terminated.isoformat(), clean_reason, agreement["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.agreement_terminate",
            "representation_agreement",
            int(agreement["id"]),
            {"code": agreement["code"], "on": terminated.isoformat()},
        )
    return get_agreement(conn, code)


# -------------------------------------------------------------- engagements


def add_engagement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    agreement_code: str,
    title: str,
    engager: str,
    scope: str,
    booked_on: str,
    starts_on: str,
    ends_on: str,
    fee_cents: int,
    notes: str = "",
) -> dict[str, Any]:
    """Book an engagement through an agreement, snapshotting the money."""
    actor = require_actor(actor)
    engagement_code = clean_code(code, "engagement code")
    choice(scope, ENGAGEMENT_SCOPES, "scope")
    bounded_cents(fee_cents, "fee_cents", minimum=1, maximum=1_000_000_000)
    booked = parse_date(booked_on, "booked_on")
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on must not precede starts_on", code="bad_engagement_dates")
    if booked > ends:
        raise ValidationError(
            "an engagement is booked by the day it ends", code="bad_engagement_dates"
        )
    with mutate(conn):
        agreement = _agreement_record(conn, agreement_code)
        if agreement["scope"] != "all" and agreement["scope"] != scope:
            raise ConflictError(
                f"agreement {agreement['code']} covers {agreement['scope']}," f" not {scope} work",
                code="scope_mismatch",
            )
        if agreement["agency_status"] != "active":
            raise StateError(
                f"agency {agreement['agency_code']} is {agreement['agency_status']}",
                code="agency_not_active",
            )
        term_start = parse_date(str(agreement["starts_on"]), "starts_on")
        if booked < term_start:
            raise ConflictError(
                f"booked {booked_on} before agreement {agreement['code']}"
                f" starts {agreement['starts_on']}",
                code="booked_outside_term",
            )
        runoff = False
        if agreement["status"] == "terminated":
            terminated = parse_date(str(agreement["terminated_on"]), "terminated_on")
            if booked > terminated:
                raise ConflictError(
                    f"agreement {agreement['code']} terminated"
                    f" {agreement['terminated_on']}; bookings after that earn"
                    " no commission here",
                    code="booked_after_termination",
                )
            horizon = terminated + timedelta(days=int(agreement["runoff_days"]))
            if starts > horizon:
                raise ConflictError(
                    f"engagement starts {starts_on}, beyond the run-off window"
                    f" ending {horizon.isoformat()}",
                    code="outside_runoff",
                )
            runoff = starts > terminated
        elif agreement["ends_on"] is not None:
            term_end = parse_date(str(agreement["ends_on"]), "ends_on")
            if booked > term_end:
                raise ConflictError(
                    f"booked {booked_on} after agreement {agreement['code']}"
                    f" ends {agreement['ends_on']}",
                    code="booked_outside_term",
                )
            runoff = starts > term_end
        money = commission_breakdown(
            fee_cents,
            int(agreement["commission_bp"]),
            int(agreement["vat_bp"]),
            int(agreement["withholding_bp"]),
        )
        if conn.execute(
            "SELECT id FROM agent_engagements WHERE code = ?", (engagement_code,)
        ).fetchone():
            raise ConflictError(
                f"engagement {engagement_code} already exists", code="engagement_exists"
            )
        cursor = conn.execute(
            "INSERT INTO agent_engagements (code, agreement_id, title, engager,"
            " scope, booked_on, starts_on, ends_on, fee_cents, commission_bp,"
            " commission_cents, vat_cents, withholding_cents, total_due_cents,"
            " artist_net_cents, runoff, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                engagement_code,
                agreement["id"],
                clean_text(title, "title", max_length=300),
                clean_text(engager, "engager"),
                scope,
                booked.isoformat(),
                starts.isoformat(),
                ends.isoformat(),
                fee_cents,
                int(agreement["commission_bp"]),
                money["commission_cents"],
                money["vat_cents"],
                money["withholding_cents"],
                money["total_due_cents"],
                money["artist_net_cents"],
                int(runoff),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "agents.engagement_add",
            "agent_engagement",
            int(cursor.lastrowid or 0),
            {
                "code": engagement_code,
                "agreement": agreement["code"],
                "fee_cents": fee_cents,
                "commission_cents": money["commission_cents"],
                "runoff": runoff,
            },
        )
    return get_engagement(conn, engagement_code)


def get_engagement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One engagement with its agreement, artist and statement state."""
    engagement = _engagement_record(conn, code)
    engagement["runoff"] = bool(engagement["runoff"])
    return engagement


def list_engagements(
    conn: sqlite3.Connection,
    *,
    agreement_code: str | None = None,
    artist_code: str | None = None,
    agency_code: str | None = None,
    status: str | None = None,
    scope: str | None = None,
) -> list[dict[str, Any]]:
    """Engagements in booking order, optionally filtered."""
    if status is not None:
        choice(status, ENGAGEMENT_STATUSES, "status")
    if scope is not None:
        choice(scope, ENGAGEMENT_SCOPES, "scope")
    clauses: list[str] = []
    params: list[Any] = []
    if agreement_code is not None:
        clauses.append("e.agreement_id = ?")
        params.append(_agreement_record(conn, agreement_code)["id"])
    if artist_code is not None:
        clauses.append("r.person_id = ?")
        params.append(people.get_person(conn, artist_code)["id"])
    if agency_code is not None:
        clauses.append("a.agency_id = ?")
        params.append(_agency_record(conn, agency_code)["id"])
    if status is not None:
        clauses.append("e.status = ?")
        params.append(status)
    if scope is not None:
        clauses.append("e.scope = ?")
        params.append(scope)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT e.code FROM agent_engagements e"
        " JOIN representation_agreements r ON r.id = e.agreement_id"
        " JOIN artist_agents a ON a.id = r.agent_id"
        f" {where} ORDER BY e.booked_on, e.code",
        params,
    ).fetchall()
    return [get_engagement(conn, str(row["code"])) for row in rows]


def _retotal_statement(conn: sqlite3.Connection, statement_id: int) -> None:
    """Recompute a draft statement's totals from its lines."""
    conn.execute(
        "UPDATE commission_statements SET"
        " fee_cents = (SELECT COALESCE(SUM(fee_cents), 0)"
        "   FROM commission_statement_lines WHERE statement_id = ?),"
        " commission_cents = (SELECT COALESCE(SUM(commission_cents), 0)"
        "   FROM commission_statement_lines WHERE statement_id = ?),"
        " vat_cents = (SELECT COALESCE(SUM(vat_cents), 0)"
        "   FROM commission_statement_lines WHERE statement_id = ?),"
        " withholding_cents = (SELECT COALESCE(SUM(withholding_cents), 0)"
        "   FROM commission_statement_lines WHERE statement_id = ?),"
        " total_due_cents = (SELECT COALESCE(SUM(total_due_cents), 0)"
        "   FROM commission_statement_lines WHERE statement_id = ?)"
        " WHERE id = ?",
        (statement_id,) * 6,
    )


def set_engagement_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Complete or cancel an engagement.

    Cancelling pulls the engagement off any draft statement and
    re-totals it; an issued statement locks the engagement.
    """
    actor = require_actor(actor)
    choice(status, ("completed", "cancelled"), "status")
    with mutate(conn):
        engagement = _engagement_record(conn, code)
        if engagement["status"] != "booked":
            raise StateError(
                f"engagement {engagement['code']} is {engagement['status']}",
                code="bad_engagement_transition",
            )
        if engagement["statement_status"] in ("issued", "paid"):
            raise StateError(
                f"engagement {engagement['code']} sits on issued statement"
                f" {engagement['statement_code']} and is locked",
                code="engagement_locked",
            )
        completed = None
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status == "completed":
            if on is None:
                raise ValidationError(
                    "completing an engagement needs the date", code="date_required"
                )
            completed = parse_date(on, "on")
            if completed < parse_date(str(engagement["starts_on"]), "starts_on"):
                raise ValidationError(
                    "an engagement cannot complete before it starts",
                    code="bad_completion_date",
                )
        elif not clean_reason:
            raise ValidationError("cancelling an engagement needs a reason", code="reason_required")
        conn.execute(
            "UPDATE agent_engagements SET status = ?, completed_on = ?,"
            " cancel_reason = ? WHERE id = ?",
            (
                status,
                completed.isoformat() if completed else None,
                clean_reason if status == "cancelled" else "",
                engagement["id"],
            ),
        )
        if status == "cancelled" and engagement["statement_code"]:
            line = conn.execute(
                "SELECT statement_id FROM commission_statement_lines" " WHERE engagement_id = ?",
                (engagement["id"],),
            ).fetchone()
            conn.execute(
                "DELETE FROM commission_statement_lines WHERE engagement_id = ?",
                (engagement["id"],),
            )
            if line is not None:
                _retotal_statement(conn, int(line["statement_id"]))
        audit.record(
            conn,
            actor,
            "agents.engagement_status",
            "agent_engagement",
            int(engagement["id"]),
            {"code": engagement["code"], "to": status},
        )
    return get_engagement(conn, code)


# --------------------------------------------------------------- statements


def create_statement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    agency_code: str,
    period_from_on: str,
    period_to_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a statement over an agency's completed engagements in a period.

    Engagements are picked up by booking date, must be completed,
    and must not already sit on another statement.
    """
    actor = require_actor(actor)
    statement_code = clean_code(code, "statement code")
    start = parse_date(period_from_on, "period_from_on")
    end = parse_date(period_to_on, "period_to_on")
    if end < start:
        raise ValidationError(
            "period_to_on must not precede period_from_on", code="bad_statement_dates"
        )
    with mutate(conn):
        agency = _agency_record(conn, agency_code)
        if conn.execute(
            "SELECT id FROM commission_statements WHERE code = ?", (statement_code,)
        ).fetchone():
            raise ConflictError(
                f"statement {statement_code} already exists", code="statement_exists"
            )
        rows = conn.execute(
            "SELECT e.* FROM agent_engagements e"
            " JOIN representation_agreements r ON r.id = e.agreement_id"
            " JOIN artist_agents a ON a.id = r.agent_id"
            " LEFT JOIN commission_statement_lines l ON l.engagement_id = e.id"
            " WHERE a.agency_id = ? AND e.status = 'completed'"
            " AND e.booked_on BETWEEN ? AND ? AND l.engagement_id IS NULL"
            " ORDER BY e.booked_on, e.code",
            (agency["id"], start.isoformat(), end.isoformat()),
        ).fetchall()
        if not rows:
            raise StateError(
                f"agency {agency['code']} has no completed, unstatemented"
                f" engagements booked {period_from_on} to {period_to_on}",
                code="statement_empty",
            )
        cursor = conn.execute(
            "INSERT INTO commission_statements (code, agency_id,"
            " period_from_on, period_to_on, created_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                statement_code,
                agency["id"],
                start.isoformat(),
                end.isoformat(),
                actor,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        statement_id = int(cursor.lastrowid or 0)
        for row in rows:
            conn.execute(
                "INSERT INTO commission_statement_lines (statement_id,"
                " engagement_id, fee_cents, commission_cents, vat_cents,"
                " withholding_cents, total_due_cents)"
                " VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    statement_id,
                    row["id"],
                    row["fee_cents"],
                    row["commission_cents"],
                    row["vat_cents"],
                    row["withholding_cents"],
                    row["total_due_cents"],
                ),
            )
        _retotal_statement(conn, statement_id)
        audit.record(
            conn,
            actor,
            "agents.statement_create",
            "commission_statement",
            statement_id,
            {"code": statement_code, "agency": agency["code"], "lines": len(rows)},
        )
    return get_statement(conn, statement_code)


def get_statement(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One statement with its lines and payments."""
    statement = _statement_record(conn, code)
    lines = conn.execute(
        "SELECT l.*, e.code AS engagement_code, e.title, e.booked_on,"
        " e.runoff, p.code AS artist_code, p.name AS artist_name,"
        " a.code AS agent_code"
        " FROM commission_statement_lines l"
        " JOIN agent_engagements e ON e.id = l.engagement_id"
        " JOIN representation_agreements r ON r.id = e.agreement_id"
        " JOIN artist_agents a ON a.id = r.agent_id"
        " JOIN people p ON p.id = r.person_id"
        " WHERE l.statement_id = ? ORDER BY e.booked_on, e.code",
        (statement["id"],),
    ).fetchall()
    statement["lines"] = [dict(row) for row in lines]
    for line in statement["lines"]:
        line["runoff"] = bool(line["runoff"])
    payments = conn.execute(
        "SELECT code, paid_on, amount_cents, method, reference"
        " FROM agent_commission_payments WHERE statement_id = ?"
        " ORDER BY paid_on, code",
        (statement["id"],),
    ).fetchall()
    statement["payments"] = [dict(row) for row in payments]
    statement["outstanding_cents"] = int(statement["total_due_cents"]) - int(
        statement["paid_cents"]
    )
    return statement


def list_statements(
    conn: sqlite3.Connection,
    *,
    agency_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Statements in period order, optionally filtered."""
    if status is not None:
        choice(status, STATEMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if agency_code is not None:
        clauses.append("agency_id = ?")
        params.append(_agency_record(conn, agency_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM commission_statements {where}" " ORDER BY period_from_on, code",
        params,
    ).fetchall()
    return [get_statement(conn, str(row["code"])) for row in rows]


def issue_statement(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Issue a draft statement; the issuer is never its creator."""
    actor = require_actor(actor)
    issued = parse_date(on, "on")
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] != "draft":
            raise StateError(
                f"statement {statement['code']} is {statement['status']}",
                code="bad_statement_transition",
            )
        if actor.casefold() == str(statement["created_by"]).casefold():
            raise ConflictError(
                f"{statement['created_by']} drafted statement"
                f" {statement['code']} and cannot issue it",
                code="issuer_is_creator",
            )
        if int(statement["line_count"]) == 0:
            raise StateError(
                f"statement {statement['code']} has no lines left to issue",
                code="statement_empty",
            )
        if issued < parse_date(str(statement["period_from_on"]), "period_from_on"):
            raise ValidationError(
                "a statement issues inside or after its period", code="bad_issue_date"
            )
        conn.execute(
            "UPDATE commission_statements SET status = 'issued',"
            " issued_by = ?, issued_on = ? WHERE id = ?",
            (actor, issued.isoformat(), statement["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.statement_issue",
            "commission_statement",
            int(statement["id"]),
            {"code": statement["code"], "total_due_cents": int(statement["total_due_cents"])},
        )
    return get_statement(conn, code)


def void_statement(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Void a draft or issued-but-unpaid statement, freeing its lines."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        statement = _statement_record(conn, code)
        if statement["status"] not in ("draft", "issued"):
            raise StateError(
                f"statement {statement['code']} is {statement['status']}",
                code="bad_statement_transition",
            )
        if int(statement["paid_cents"]) > 0:
            raise StateError(
                f"statement {statement['code']} already has payments against it",
                code="statement_has_payments",
            )
        conn.execute(
            "DELETE FROM commission_statement_lines WHERE statement_id = ?",
            (statement["id"],),
        )
        conn.execute(
            "UPDATE commission_statements SET status = 'void', void_reason = ?,"
            " fee_cents = 0, commission_cents = 0, vat_cents = 0,"
            " withholding_cents = 0, total_due_cents = 0 WHERE id = ?",
            (clean_reason, statement["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.statement_void",
            "commission_statement",
            int(statement["id"]),
            {"code": statement["code"], "reason": clean_reason},
        )
    return get_statement(conn, code)


def record_payment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    statement_code: str,
    paid_on: str,
    amount_cents: int,
    method: str = "transfer",
    reference: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record a payment against an issued statement, never overpaying."""
    actor = require_actor(actor)
    payment_code = clean_code(code, "payment code")
    choice(method, PAYMENT_METHODS, "method")
    bounded_cents(amount_cents, "amount_cents", minimum=1, maximum=10_000_000_000)
    paid = parse_date(paid_on, "paid_on")
    with mutate(conn):
        statement = _statement_record(conn, statement_code)
        if statement["status"] != "issued":
            raise StateError(
                f"statement {statement['code']} is {statement['status']};"
                " only an issued statement takes payments",
                code="bad_statement_transition",
            )
        if paid < parse_date(str(statement["issued_on"]), "issued_on"):
            raise ValidationError(
                "a payment cannot predate the issue date", code="bad_payment_date"
            )
        outstanding = int(statement["total_due_cents"]) - int(statement["paid_cents"])
        if amount_cents > outstanding:
            raise ConflictError(
                f"statement {statement['code']} has {outstanding} cent(s)"
                f" outstanding, not {amount_cents}",
                code="payment_too_large",
            )
        if conn.execute(
            "SELECT id FROM agent_commission_payments WHERE code = ?", (payment_code,)
        ).fetchone():
            raise ConflictError(f"payment {payment_code} already exists", code="payment_exists")
        cursor = conn.execute(
            "INSERT INTO agent_commission_payments (code, statement_id, paid_on,"
            " amount_cents, method, reference, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                payment_code,
                statement["id"],
                paid.isoformat(),
                amount_cents,
                method,
                clean_text(reference, "reference", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        new_paid = int(statement["paid_cents"]) + amount_cents
        new_status = "paid" if new_paid == int(statement["total_due_cents"]) else "issued"
        conn.execute(
            "UPDATE commission_statements SET paid_cents = ?, status = ?" " WHERE id = ?",
            (new_paid, new_status, statement["id"]),
        )
        audit.record(
            conn,
            actor,
            "agents.payment_record",
            "commission_payment",
            int(cursor.lastrowid or 0),
            {
                "code": payment_code,
                "statement": statement["code"],
                "amount_cents": amount_cents,
                "statement_status": new_status,
            },
        )
    return get_statement(conn, statement_code)


# ------------------------------------------------------------------ reports


def top_earners_report(
    conn: sqlite3.Connection, *, from_on: str, to_on: str, limit: int = 10
) -> dict[str, Any]:
    """Artists ranked by engagement fees booked in a period."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    bounded_int(limit, "limit", minimum=1, maximum=100)
    engagements = [
        item
        for item in list_engagements(conn)
        if item["status"] != "cancelled"
        and start.isoformat() <= str(item["booked_on"]) <= end.isoformat()
    ]
    by_artist: dict[str, dict[str, Any]] = {}
    for item in engagements:
        bucket = by_artist.setdefault(
            str(item["artist_code"]),
            {
                "artist_code": item["artist_code"],
                "artist_name": item["artist_name"],
                "engagements": 0,
                "fee_cents": 0,
                "commission_cents": 0,
                "artist_net_cents": 0,
            },
        )
        bucket["engagements"] += 1
        bucket["fee_cents"] += int(item["fee_cents"])
        bucket["commission_cents"] += int(item["commission_cents"])
        bucket["artist_net_cents"] += int(item["artist_net_cents"])
    ranked = sorted(
        by_artist.values(),
        key=lambda bucket: (-int(bucket["fee_cents"]), str(bucket["artist_code"])),
    )
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "artists": ranked[:limit],
        "artist_count": len(ranked),
        "engagements": len(engagements),
        "fee_cents": sum(int(item["fee_cents"]) for item in engagements),
        "commission_cents": sum(int(item["commission_cents"]) for item in engagements),
    }


def outstanding_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Issued-but-unpaid commission by agency, oldest statement first."""
    statements = list_statements(conn, status="issued")
    by_agency: dict[str, dict[str, Any]] = {}
    for statement in statements:
        bucket = by_agency.setdefault(
            str(statement["agency_code"]),
            {
                "agency_code": statement["agency_code"],
                "agency_name": statement["agency_name"],
                "statements": 0,
                "total_due_cents": 0,
                "paid_cents": 0,
                "outstanding_cents": 0,
                "oldest_issued_on": statement["issued_on"],
            },
        )
        bucket["statements"] += 1
        bucket["total_due_cents"] += int(statement["total_due_cents"])
        bucket["paid_cents"] += int(statement["paid_cents"])
        bucket["outstanding_cents"] += int(statement["outstanding_cents"])
        if str(statement["issued_on"]) < str(bucket["oldest_issued_on"]):
            bucket["oldest_issued_on"] = statement["issued_on"]
    agencies = sorted(
        by_agency.values(),
        key=lambda bucket: (-int(bucket["outstanding_cents"]), str(bucket["agency_code"])),
    )
    return {
        "agencies": agencies,
        "agency_count": len(agencies),
        "statements": statements,
        "statement_count": len(statements),
        "outstanding_cents": sum(int(item["outstanding_cents"]) for item in agencies),
    }


def expiring_agreements_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 90
) -> dict[str, Any]:
    """Live agreements ending inside a window (or already lapsed)."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = on + timedelta(days=within_days)
    expiring: list[dict[str, Any]] = []
    open_ended = 0
    for agreement in list_agreements(conn, status="active", as_of=as_of):
        if not agreement["ends_on"]:
            open_ended += 1
            continue
        ends = parse_date(str(agreement["ends_on"]), "ends_on")
        if ends <= horizon:
            expiring.append({**agreement, "days_left": (ends - on).days, "lapsed": ends < on})
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "agreements": expiring,
        "agreement_count": len(expiring),
        "lapsed": sum(1 for item in expiring if item["lapsed"]),
        "open_ended": open_ended,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen agents position: roster, bookings, money owed."""
    on = parse_date(as_of, "as_of")
    outstanding = outstanding_report(conn)
    expiring = expiring_agreements_report(conn, as_of=as_of)
    draft_statements = list_statements(conn, status="draft")
    booked = list_engagements(conn, status="booked")
    overdue_completion = [
        item for item in booked if parse_date(str(item["ends_on"]), "ends_on") < on
    ]
    unstatemented = [
        item for item in list_engagements(conn, status="completed") if not item["statement_code"]
    ]
    attention = (
        len(overdue_completion)
        + len(draft_statements)
        + int(expiring["lapsed"])
        + (1 if int(outstanding["outstanding_cents"]) > 0 else 0)
    )
    return {
        "as_of": on.isoformat(),
        "active_agencies": len(list_agencies(conn, status="active")),
        "active_agents": len(list_agents(conn, status="active")),
        "live_agreements": len(list_agreements(conn, status="active")),
        "agreements_expiring_soon": expiring["agreement_count"],
        "lapsed_agreements": expiring["lapsed"],
        "booked_engagements": len(booked),
        "overdue_completions": len(overdue_completion),
        "unstatemented_completed": len(unstatemented),
        "unstatemented_commission_cents": sum(
            int(item["total_due_cents"]) for item in unstatemented
        ),
        "draft_statements": len(draft_statements),
        "issued_unpaid_statements": outstanding["statement_count"],
        "outstanding_cents": outstanding["outstanding_cents"],
        "attention_count": attention,
    }
