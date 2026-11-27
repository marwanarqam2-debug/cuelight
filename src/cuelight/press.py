"""Press and reviews: outlets, critics, press nights and pull quotes.

A press night is not just free tickets. Each performance that admits
the press first gets an **allocation**: a seat cap carved out of the
house, an RSVP deadline before curtain, and an embargo moment before
which nothing may be published. Invitations draw against the cap --
invited, accepted and attended seats all count, declined and
cancelled ones free theirs -- and one critic holds at most one live
invitation per performance. The invitation walks
``invited -> accepted/declined -> attended/no_show`` (or
``cancelled`` from any live state), with the clock checked at every
step: no accepting after the deadline, no attending outside the
performance window, no no-show before curtain.

A **review** can only be recorded against an attended invitation,
one per invitation. Star ratings are stored in half-stars (0-10) so
arithmetic stays exact, and the verdict word must agree with the
stars -- a rave is 4.5 stars or more, a pan at most one. Publishing
before the embargo does not get refused (the review is already out);
it is recorded as a breach, so the outlet's record shows it.
Retracting a review retires every pull quote taken from it.

**Pull quotes** walk ``proposed -> approved/rejected -> in_use ->
retired``; only quotes from published (not retracted) reviews can be
approved or put into use, and putting one into use records where it
ran. Reports cover a production's press night (response, attendance
and no-show rates, average stars, verdict split, breaches), an
outlet's track record, the embargo-breach list, the RSVP chase list,
and the approved quote sheet a marketing team can actually print.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import timedelta
from typing import Any

from cuelight import audit, productions, records
from cuelight.db import mutate, row_dict
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

OUTLET_KINDS = ("newspaper", "magazine", "broadcast", "online", "podcast", "blog")
REACH_TIERS = ("national", "regional", "local", "trade")
CONTACT_ROLES = ("critic", "editor", "photographer", "producer", "presenter")
INVITATION_STATUSES = ("invited", "accepted", "declined", "attended", "no_show", "cancelled")
VERDICTS = ("rave", "positive", "mixed", "negative", "pan")
QUOTE_STATUSES = ("proposed", "approved", "rejected", "in_use", "retired")

LIVE_INVITATIONS = ("invited", "accepted", "attended")
# Half-star bands each verdict word must sit in (rating_half 0..10).
VERDICT_BANDS = {
    "rave": (9, 10),
    "positive": (7, 8),
    "mixed": (5, 6),
    "negative": (3, 4),
    "pan": (0, 2),
}
ATTEND_EARLY_MINUTES = 120
ATTEND_LATE_MINUTES = 180


def _moment(value: str, field: str = "at") -> str:
    return format_datetime(parse_datetime(value, field))


# ------------------------------------------------------------------ outlets


def _outlet_view(conn: sqlite3.Connection, outlet_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT o.*,
               (SELECT COUNT(*) FROM press_contacts c
                 WHERE c.outlet_id = o.id AND c.status = 'active')
                   AS active_contacts,
               (SELECT COUNT(*) FROM critic_reviews r
                  JOIN press_invitations i ON i.id = r.invitation_id
                  JOIN press_contacts c ON c.id = i.contact_id
                 WHERE c.outlet_id = o.id AND r.status = 'published')
                   AS reviews,
               (SELECT COUNT(*) FROM critic_reviews r
                  JOIN press_invitations i ON i.id = r.invitation_id
                  JOIN press_contacts c ON c.id = i.contact_id
                 WHERE c.outlet_id = o.id AND r.embargo_breached = 1)
                   AS embargo_breaches
          FROM media_outlets o WHERE o.id = ?
        """,
        (outlet_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"media outlet #{outlet_id} does not exist", code="outlet_not_found")
    return view


def get_outlet(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one media outlet by code."""
    row = conn.execute(
        "SELECT id FROM media_outlets WHERE code = ?", (clean_code(code, "outlet code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"media outlet {code} does not exist", code="outlet_not_found")
    return _outlet_view(conn, int(row["id"]))


def add_outlet(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    reach_tier: str = "regional",
    website: str = "",
) -> dict[str, Any]:
    """Register a media outlet that may be invited to press nights."""
    code = clean_code(code, "outlet code")
    kind = _choice(kind, OUTLET_KINDS, "kind")
    reach_tier = _choice(reach_tier, REACH_TIERS, "reach_tier")
    with mutate(conn):
        if conn.execute("SELECT 1 FROM media_outlets WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"media outlet {code} already exists", code="duplicate_outlet")
        cursor = conn.execute(
            "INSERT INTO media_outlets (code, name, kind, reach_tier, website)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                code,
                clean_text(name, "name"),
                kind,
                reach_tier,
                clean_text(website, "website", max_length=300, allow_empty=True),
            ),
        )
        outlet_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "press.outlet_add", "media_outlet", outlet_id, {"code": code})
    return _outlet_view(conn, outlet_id)


def set_outlet_status(
    conn: sqlite3.Connection, actor: str, code: str, *, status: str
) -> dict[str, Any]:
    """Activate or deactivate an outlet; inactive outlets get no invites."""
    status = _choice(status, ("active", "inactive"), "status")
    with mutate(conn):
        outlet = get_outlet(conn, code)
        if outlet["status"] == status:
            raise StateError(f"outlet {outlet['code']} is already {status}", code="bad_transition")
        conn.execute("UPDATE media_outlets SET status = ? WHERE id = ?", (status, outlet["id"]))
        audit.record(
            conn,
            actor,
            "press.outlet_status",
            "media_outlet",
            int(outlet["id"]),
            {"status": status},
        )
    return _outlet_view(conn, int(outlet["id"]))


def list_outlets(
    conn: sqlite3.Connection, *, kind: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List media outlets, national reach first."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, OUTLET_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "inactive"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT id FROM media_outlets {where}
         ORDER BY CASE reach_tier WHEN 'national' THEN 0 WHEN 'regional' THEN 1
                  WHEN 'trade' THEN 2 ELSE 3 END, name
        """,
        params,
    ).fetchall()
    return [_outlet_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- contacts


def _contact_view(conn: sqlite3.Connection, contact_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, o.code AS outlet_code, o.name AS outlet_name,
               o.status AS outlet_status,
               (SELECT COUNT(*) FROM press_invitations i
                 WHERE i.contact_id = c.id AND i.status = 'attended')
                   AS attended,
               (SELECT COUNT(*) FROM press_invitations i
                 WHERE i.contact_id = c.id AND i.status = 'no_show')
                   AS no_shows
          FROM press_contacts c
          JOIN media_outlets o ON o.id = c.outlet_id
         WHERE c.id = ?
        """,
        (contact_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"press contact #{contact_id} does not exist", code="contact_not_found")
    return view


def get_contact(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one press contact by code."""
    row = conn.execute(
        "SELECT id FROM press_contacts WHERE code = ?", (clean_code(code, "contact code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"press contact {code} does not exist", code="contact_not_found")
    return _contact_view(conn, int(row["id"]))


def add_contact(
    conn: sqlite3.Connection,
    actor: str,
    *,
    outlet_code: str,
    code: str,
    name: str,
    email: str,
    role: str = "critic",
) -> dict[str, Any]:
    """Add a critic/editor to an outlet; codes and emails are unique."""
    with mutate(conn):
        outlet = get_outlet(conn, outlet_code)
        code = clean_code(code, "contact code")
        role = _choice(role, CONTACT_ROLES, "role")
        email = clean_email(email)
        if conn.execute("SELECT 1 FROM press_contacts WHERE code = ?", (code,)).fetchone():
            raise ConflictError(f"press contact {code} already exists", code="duplicate_contact")
        if conn.execute("SELECT 1 FROM press_contacts WHERE email = ?", (email,)).fetchone():
            raise ConflictError(
                f"{email} is already a press contact", code="duplicate_contact_email"
            )
        cursor = conn.execute(
            "INSERT INTO press_contacts (outlet_id, code, name, email, role)"
            " VALUES (?, ?, ?, ?, ?)",
            (outlet["id"], code, clean_text(name, "name"), email, role),
        )
        contact_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "press.contact_add",
            "press_contact",
            contact_id,
            {"code": code, "outlet": outlet["code"]},
        )
    return _contact_view(conn, contact_id)


def set_contact_status(
    conn: sqlite3.Connection, actor: str, code: str, *, status: str
) -> dict[str, Any]:
    """Activate or deactivate a press contact."""
    status = _choice(status, ("active", "inactive"), "status")
    with mutate(conn):
        contact = get_contact(conn, code)
        if contact["status"] == status:
            raise StateError(
                f"contact {contact['code']} is already {status}", code="bad_transition"
            )
        conn.execute("UPDATE press_contacts SET status = ? WHERE id = ?", (status, contact["id"]))
        audit.record(
            conn,
            actor,
            "press.contact_status",
            "press_contact",
            int(contact["id"]),
            {"status": status},
        )
    return _contact_view(conn, int(contact["id"]))


def list_contacts(
    conn: sqlite3.Connection, *, outlet_code: str | None = None, role: str | None = None
) -> list[dict[str, Any]]:
    """List press contacts, optionally for one outlet or role."""
    clauses: list[str] = []
    params: list[Any] = []
    if outlet_code is not None:
        clauses.append("c.outlet_id = ?")
        params.append(get_outlet(conn, outlet_code)["id"])
    if role is not None:
        clauses.append("c.role = ?")
        params.append(_choice(role, CONTACT_ROLES, "role"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.id FROM press_contacts c {where} ORDER BY c.name", params
    ).fetchall()
    return [_contact_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- allocations


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pf.*, pr.code AS production_code, pr.title, pr.runtime_minutes
          FROM performances pf
          JOIN productions pr ON pr.id = pf.production_id
         WHERE pf.id = ?
        """,
        (performance_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"performance #{performance_id} does not exist", code="performance_not_found"
        )
    return view


def _allocation_view(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT a.*, pf.starts_at AS curtain, pf.kind AS performance_kind,
               pf.capacity, pr.code AS production_code,
               COALESCE((SELECT SUM(seats) FROM press_invitations i
                          WHERE i.performance_id = a.performance_id
                            AND i.status IN ('invited', 'accepted', 'attended')), 0)
                   AS seats_committed
          FROM press_allocations a
          JOIN performances pf ON pf.id = a.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE a.performance_id = ?
        """,
        (performance_id,),
    ).fetchone()
    view = row_dict(row)
    if view is not None:
        view["seats_remaining"] = int(view["seat_cap"]) - int(view["seats_committed"])
    return view


def get_allocation(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """The press allocation for a performance, with seats committed."""
    _performance(conn, performance_id)
    view = _allocation_view(conn, performance_id)
    if view is None:
        raise NotFoundError(
            f"performance #{performance_id} has no press allocation", code="allocation_not_found"
        )
    return view


def set_allocation(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    seat_cap: int,
    rsvp_deadline: str,
    embargo_until: str,
    notes: str = "",
) -> dict[str, Any]:
    """Declare (or revise) a performance's press seat cap and embargo.

    The cap cannot exceed the house, the RSVP deadline must fall
    before curtain, the embargo cannot lift before curtain, and a
    revised cap cannot strand seats already committed.
    """
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] in ("cancelled", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_closed",
            )
        seat_cap = bounded_int(seat_cap, "seat_cap", minimum=1, maximum=10_000)
        capacity = int(performance["capacity"])
        if capacity > 0 and seat_cap > capacity:
            raise ValidationError(
                f"seat_cap {seat_cap} exceeds the house capacity {capacity}", code="cap_over_house"
            )
        deadline = _moment(rsvp_deadline, "rsvp_deadline")
        embargo = _moment(embargo_until, "embargo_until")
        curtain = str(performance["starts_at"])
        if deadline >= curtain:
            raise ValidationError("rsvp_deadline must fall before curtain", code="bad_deadline")
        if embargo < curtain:
            raise ValidationError("embargo_until cannot lift before curtain", code="bad_embargo")
        existing = _allocation_view(conn, performance_id)
        if existing is not None and seat_cap < int(existing["seats_committed"]):
            raise ConflictError(
                f"{existing['seats_committed']} press seats are already committed;"
                f" the cap cannot drop to {seat_cap}",
                code="cap_below_committed",
            )
        clean_notes = clean_text(notes, "notes", max_length=500, allow_empty=True)
        conn.execute(
            """
            INSERT INTO press_allocations
                (performance_id, seat_cap, rsvp_deadline, embargo_until, notes)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT (performance_id) DO UPDATE SET
                seat_cap = excluded.seat_cap,
                rsvp_deadline = excluded.rsvp_deadline,
                embargo_until = excluded.embargo_until,
                notes = excluded.notes
            """,
            (performance_id, seat_cap, deadline, embargo, clean_notes),
        )
        audit.record(
            conn,
            actor,
            "press.allocation_set",
            "performance",
            performance_id,
            {"seat_cap": seat_cap, "embargo_until": embargo},
        )
    return get_allocation(conn, performance_id)


# -------------------------------------------------------------- invitations


def _invitation_view(conn: sqlite3.Connection, invitation_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, c.code AS contact_code, c.name AS contact_name,
               c.email AS contact_email, o.code AS outlet_code,
               o.name AS outlet_name, pf.starts_at AS curtain,
               pf.kind AS performance_kind, pr.code AS production_code,
               pr.title AS production_title, a.embargo_until,
               (SELECT r.id FROM critic_reviews r
                 WHERE r.invitation_id = i.id) AS review_id
          FROM press_invitations i
          JOIN press_contacts c ON c.id = i.contact_id
          JOIN media_outlets o ON o.id = c.outlet_id
          JOIN performances pf ON pf.id = i.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN press_allocations a ON a.performance_id = i.performance_id
         WHERE i.id = ?
        """,
        (invitation_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"press invitation #{invitation_id} does not exist", code="invitation_not_found"
        )
    return view


def get_invitation(conn: sqlite3.Connection, invitation_id: int) -> dict[str, Any]:
    """Fetch one press invitation by id."""
    return _invitation_view(conn, invitation_id)


def invite(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    contact_code: str,
    seats: int = 1,
    invited_at: str,
    ticket_reference: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Invite a press contact, drawing seats against the allocation cap."""
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] in ("cancelled", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_closed",
            )
        allocation = get_allocation(conn, performance_id)
        contact = get_contact(conn, contact_code)
        if contact["status"] != "active" or contact["outlet_status"] != "active":
            raise StateError(
                f"{contact['code']} ({contact['outlet_code']}) is not active press",
                code="contact_inactive",
            )
        seats = bounded_int(seats, "seats", minimum=1, maximum=4)
        invited = _moment(invited_at, "invited_at")
        if invited >= str(performance["starts_at"]):
            raise ValidationError("invitations go out before curtain", code="bad_time")
        live = conn.execute(
            "SELECT id FROM press_invitations WHERE performance_id = ? AND contact_id = ?"
            " AND status IN ('invited', 'accepted', 'attended')",
            (performance_id, contact["id"]),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"{contact['code']} already holds invitation #{live['id']} for this performance",
                code="duplicate_invitation",
            )
        if seats > int(allocation["seats_remaining"]):
            raise ConflictError(
                f"only {allocation['seats_remaining']} press seats remain"
                f" of the {allocation['seat_cap']} cap",
                code="press_cap_full",
            )
        cursor = conn.execute(
            "INSERT INTO press_invitations (performance_id, contact_id, seats,"
            " status, invited_at, ticket_reference, notes)"
            " VALUES (?, ?, ?, 'invited', ?, ?, ?)",
            (
                performance_id,
                contact["id"],
                seats,
                invited,
                clean_text(ticket_reference, "ticket_reference", max_length=60, allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        invitation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "press.invite",
            "press_invitation",
            invitation_id,
            {"contact": contact["code"], "seats": seats},
        )
    return _invitation_view(conn, invitation_id)


def list_invitations(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    production_code: str | None = None,
    contact_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List invitations, earliest curtain first."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        clauses.append("i.performance_id = ?")
        params.append(performance_id)
    if production_code is not None:
        clauses.append("pf.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if contact_code is not None:
        clauses.append("i.contact_id = ?")
        params.append(get_contact(conn, contact_code)["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(_choice(status, INVITATION_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT i.id FROM press_invitations i
          JOIN performances pf ON pf.id = i.performance_id {where}
         ORDER BY pf.starts_at, i.id
        """,
        params,
    ).fetchall()
    return [_invitation_view(conn, int(row["id"])) for row in rows]


def _move_invitation(
    conn: sqlite3.Connection,
    actor: str,
    invitation_id: int,
    *,
    from_statuses: tuple[str, ...],
    to_status: str,
    at: str,
    stamp_column: str | None,
    action: str,
    guard: Callable[[dict[str, Any]], None] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's invitation checks against the
    # invitation as read inside the write transaction.
    with mutate(conn):
        invitation = _invitation_view(conn, invitation_id)
        if guard is not None:
            guard(invitation)
        if invitation["status"] not in from_statuses:
            raise StateError(
                f"invitation #{invitation_id} is {invitation['status']};"
                f" it cannot become {to_status}",
                code="bad_transition",
            )
        moment = _moment(at)
        if moment < str(invitation["invited_at"]):
            raise ValidationError("the change cannot predate the invitation", code="bad_time")
        if stamp_column is not None:
            records.require_identifier(
                stamp_column, frozenset({"attended_at", "responded_at"}), "column"
            )
        stamp = f", {stamp_column} = ?" if stamp_column else ""
        params: tuple[Any, ...] = (
            (to_status, moment, invitation_id)
            if stamp_column
            else (
                to_status,
                invitation_id,
            )
        )
        conn.execute(f"UPDATE press_invitations SET status = ?{stamp} WHERE id = ?", params)
        audit.record(conn, actor, action, "press_invitation", invitation_id, {"status": to_status})
    return _invitation_view(conn, invitation_id)


def respond_invitation(
    conn: sqlite3.Connection,
    actor: str,
    invitation_id: int,
    *,
    accepted: bool,
    at: str,
    allow_late: bool = False,
) -> dict[str, Any]:
    """Record an RSVP; accepting after the deadline needs an override."""

    def guard(invitation: dict[str, Any]) -> None:
        allocation = get_allocation(conn, int(invitation["performance_id"]))
        moment = _moment(at)
        if accepted and not allow_late and moment > str(allocation["rsvp_deadline"]):
            raise StateError(
                f"the RSVP deadline {allocation['rsvp_deadline']} has passed;"
                " pass allow_late to seat them anyway",
                code="rsvp_late",
            )

    guard(_invitation_view(conn, invitation_id))
    return _move_invitation(
        conn,
        actor,
        invitation_id,
        from_statuses=("invited",),
        to_status="accepted" if accepted else "declined",
        at=at,
        stamp_column="responded_at",
        action="press.rsvp_accept" if accepted else "press.rsvp_decline",
        guard=guard,
    )


def attend_invitation(
    conn: sqlite3.Connection, actor: str, invitation_id: int, *, at: str
) -> dict[str, Any]:
    """Mark an accepted critic as in the house, inside the show window."""

    def guard(invitation: dict[str, Any]) -> None:
        performance = _performance(conn, int(invitation["performance_id"]))
        curtain = parse_datetime(str(performance["starts_at"]), "starts_at")
        runtime = int(performance["runtime_minutes"]) or 120
        moment = parse_datetime(at, "at")
        opens = curtain - timedelta(minutes=ATTEND_EARLY_MINUTES)
        closes = curtain + timedelta(minutes=runtime + ATTEND_LATE_MINUTES)
        if not opens <= moment <= closes:
            raise ValidationError(
                f"attendance must fall between {format_datetime(opens)}"
                f" and {format_datetime(closes)}",
                code="outside_show_window",
            )

    guard(_invitation_view(conn, invitation_id))
    return _move_invitation(
        conn,
        actor,
        invitation_id,
        from_statuses=("accepted",),
        to_status="attended",
        at=at,
        stamp_column="attended_at",
        action="press.attend",
        guard=guard,
    )


def no_show_invitation(
    conn: sqlite3.Connection, actor: str, invitation_id: int, *, at: str
) -> dict[str, Any]:
    """Mark an accepted critic who never arrived; only after curtain."""

    def guard(invitation: dict[str, Any]) -> None:
        if _moment(at) < str(invitation["curtain"]):
            raise ValidationError("a no-show is only known after curtain", code="bad_time")

    guard(_invitation_view(conn, invitation_id))
    return _move_invitation(
        conn,
        actor,
        invitation_id,
        from_statuses=("accepted",),
        to_status="no_show",
        at=at,
        stamp_column=None,
        action="press.no_show",
        guard=guard,
    )


def cancel_invitation(
    conn: sqlite3.Connection, actor: str, invitation_id: int, *, at: str
) -> dict[str, Any]:
    """Cancel a live invitation, freeing its seats back to the cap."""
    return _move_invitation(
        conn,
        actor,
        invitation_id,
        from_statuses=("invited", "accepted"),
        to_status="cancelled",
        at=at,
        stamp_column=None,
        action="press.invite_cancel",
    )


def chase_list(conn: sqlite3.Connection, *, now: str) -> list[dict[str, Any]]:
    """Invitations still unanswered whose RSVP deadline has passed."""
    moment = _moment(now, "now")
    rows = conn.execute(
        """
        SELECT i.id FROM press_invitations i
          JOIN press_allocations a ON a.performance_id = i.performance_id
          JOIN performances pf ON pf.id = i.performance_id
         WHERE i.status = 'invited' AND a.rsvp_deadline < ?
           AND pf.starts_at > ?
         ORDER BY a.rsvp_deadline, i.id
        """,
        (moment, moment),
    ).fetchall()
    return [_invitation_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reviews


def _review_view(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT r.*, i.performance_id, i.contact_id,
               c.code AS contact_code, c.name AS contact_name,
               o.code AS outlet_code, o.name AS outlet_name,
               pf.starts_at AS curtain, pr.code AS production_code,
               pr.title AS production_title, a.embargo_until,
               (SELECT COUNT(*) FROM pull_quotes q
                 WHERE q.review_id = r.id AND q.status IN ('approved', 'in_use'))
                   AS live_quotes
          FROM critic_reviews r
          JOIN press_invitations i ON i.id = r.invitation_id
          JOIN press_contacts c ON c.id = i.contact_id
          JOIN media_outlets o ON o.id = c.outlet_id
          JOIN performances pf ON pf.id = i.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN press_allocations a ON a.performance_id = i.performance_id
         WHERE r.id = ?
        """,
        (review_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"press review #{review_id} does not exist", code="review_not_found")
    view["stars"] = None if view["rating_half"] is None else int(view["rating_half"]) / 2
    view["embargo_breached"] = bool(view["embargo_breached"])
    return view


def get_review(conn: sqlite3.Connection, review_id: int) -> dict[str, Any]:
    """Fetch one review by id."""
    return _review_view(conn, review_id)


def record_review(
    conn: sqlite3.Connection,
    actor: str,
    invitation_id: int,
    *,
    published_at: str,
    verdict: str,
    rating_half: int | None = None,
    headline: str = "",
    url: str = "",
) -> dict[str, Any]:
    """Record the review an attended critic published.

    The verdict word must agree with the stars; publishing inside the
    embargo is recorded as a breach rather than refused.
    """
    with mutate(conn):
        invitation = _invitation_view(conn, invitation_id)
        if invitation["status"] != "attended":
            raise StateError(
                f"invitation #{invitation_id} is {invitation['status']};"
                " only an attended critic can review",
                code="not_attended",
            )
        if invitation["review_id"] is not None:
            raise ConflictError(
                f"invitation #{invitation_id} already has review #{invitation['review_id']}",
                code="duplicate_review",
            )
        verdict = _choice(verdict, VERDICTS, "verdict")
        if rating_half is not None:
            rating_half = bounded_int(rating_half, "rating_half", minimum=0, maximum=10)
            low, high = VERDICT_BANDS[verdict]
            if not low <= rating_half <= high:
                raise ValidationError(
                    f"a {verdict} verdict is {low / 2}-{high / 2} stars," f" not {rating_half / 2}",
                    code="verdict_rating_mismatch",
                )
        published = _moment(published_at, "published_at")
        if published < str(invitation["curtain"]):
            raise ValidationError("a review cannot publish before curtain", code="bad_time")
        embargo = invitation["embargo_until"]
        breached = 1 if embargo is not None and published < str(embargo) else 0
        cursor = conn.execute(
            "INSERT INTO critic_reviews (invitation_id, published_at, rating_half,"
            " verdict, headline, url, embargo_breached)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                invitation_id,
                published,
                rating_half,
                verdict,
                clean_text(headline, "headline", max_length=300, allow_empty=True),
                clean_text(url, "url", max_length=500, allow_empty=True),
                breached,
            ),
        )
        review_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "press.review_record",
            "critic_review",
            review_id,
            {"verdict": verdict, "embargo_breached": bool(breached)},
        )
    return _review_view(conn, review_id)


def retract_review(
    conn: sqlite3.Connection, actor: str, review_id: int, *, at: str, reason: str
) -> dict[str, Any]:
    """Retract a published review, retiring every quote taken from it."""
    with mutate(conn):
        review = _review_view(conn, review_id)
        if review["status"] != "published":
            raise StateError(f"review #{review_id} is already retracted", code="bad_transition")
        moment = _moment(at)
        if moment < str(review["published_at"]):
            raise ValidationError("retraction cannot predate publication", code="bad_time")
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE critic_reviews SET status = 'retracted', retracted_at = ?,"
            " retraction_reason = ? WHERE id = ?",
            (moment, clean_reason, review_id),
        )
        retired = conn.execute(
            "UPDATE pull_quotes SET status = 'retired'"
            " WHERE review_id = ? AND status IN ('proposed', 'approved', 'in_use')",
            (review_id,),
        ).rowcount
        audit.record(
            conn,
            actor,
            "press.review_retract",
            "critic_review",
            review_id,
            {"quotes_retired": retired},
        )
    return _review_view(conn, review_id)


def list_reviews(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    outlet_code: str | None = None,
    status: str | None = None,
    breached_only: bool = False,
) -> list[dict[str, Any]]:
    """List reviews, best stars first, unrated last."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("pf.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if outlet_code is not None:
        clauses.append("o.id = ?")
        params.append(get_outlet(conn, outlet_code)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(_choice(status, ("published", "retracted"), "status"))
    if breached_only:
        clauses.append("r.embargo_breached = 1")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT r.id FROM critic_reviews r
          JOIN press_invitations i ON i.id = r.invitation_id
          JOIN press_contacts c ON c.id = i.contact_id
          JOIN media_outlets o ON o.id = c.outlet_id
          JOIN performances pf ON pf.id = i.performance_id {where}
         ORDER BY r.rating_half IS NULL, r.rating_half DESC, r.published_at
        """,
        params,
    ).fetchall()
    return [_review_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- quotes


def _quote_view(conn: sqlite3.Connection, quote_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT q.*, r.verdict, r.rating_half, r.status AS review_status,
               c.name AS contact_name, o.code AS outlet_code,
               o.name AS outlet_name, pr.code AS production_code,
               pr.title AS production_title
          FROM pull_quotes q
          JOIN critic_reviews r ON r.id = q.review_id
          JOIN press_invitations i ON i.id = r.invitation_id
          JOIN press_contacts c ON c.id = i.contact_id
          JOIN media_outlets o ON o.id = c.outlet_id
          JOIN performances pf ON pf.id = i.performance_id
          JOIN productions pr ON pr.id = pf.production_id
         WHERE q.id = ?
        """,
        (quote_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"press quote #{quote_id} does not exist", code="quote_not_found")
    view["stars"] = None if view["rating_half"] is None else int(view["rating_half"]) / 2
    if not view["attribution"]:
        view["attribution"] = f"{view['contact_name']}, {view['outlet_name']}"
    return view


def get_quote(conn: sqlite3.Connection, quote_id: int) -> dict[str, Any]:
    """Fetch one pull quote by id."""
    return _quote_view(conn, quote_id)


def propose_quote(
    conn: sqlite3.Connection,
    actor: str,
    review_id: int,
    *,
    quote: str,
    attribution: str = "",
) -> dict[str, Any]:
    """Propose a pull quote from a published review."""
    with mutate(conn):
        review = _review_view(conn, review_id)
        if review["status"] != "published":
            raise StateError("quotes come from published reviews only", code="review_retracted")
        text = clean_text(quote, "quote", max_length=300)
        duplicate = conn.execute(
            "SELECT id FROM pull_quotes WHERE review_id = ? AND quote = ?"
            " AND status IN ('proposed', 'approved', 'in_use')",
            (review_id, text),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"that quote is already #{duplicate['id']} from this review", code="duplicate_quote"
            )
        cursor = conn.execute(
            "INSERT INTO pull_quotes (review_id, quote, attribution) VALUES (?, ?, ?)",
            (review_id, text, clean_text(attribution, "attribution", allow_empty=True)),
        )
        quote_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "press.quote_propose", "pull_quote", quote_id, {})
    return _quote_view(conn, quote_id)


def _move_quote(
    conn: sqlite3.Connection,
    actor: str,
    quote_id: int,
    *,
    from_statuses: tuple[str, ...],
    to_status: str,
    action: str,
    extra: dict[str, Any] | None = None,
) -> dict[str, Any]:
    with mutate(conn):
        quote = _quote_view(conn, quote_id)
        if quote["status"] not in from_statuses:
            raise StateError(
                f"quote #{quote_id} is {quote['status']}; it cannot become {to_status}",
                code="bad_transition",
            )
        if to_status in ("approved", "in_use") and quote["review_status"] != "published":
            raise StateError("the source review is retracted", code="review_retracted")
        updates = extra or {}
        assignments = (
            ", "
            + records.assignments_sql(updates, frozenset({"approved_at", "approved_by", "used_in"}))
            if updates
            else ""
        )
        conn.execute(
            f"UPDATE pull_quotes SET status = ?{assignments} WHERE id = ?",
            (to_status, *updates.values(), quote_id),
        )
        audit.record(conn, actor, action, "pull_quote", quote_id, {"status": to_status})
    return _quote_view(conn, quote_id)


def approve_quote(
    conn: sqlite3.Connection, actor: str, quote_id: int, *, at: str
) -> dict[str, Any]:
    """Approve a proposed quote for marketing use, stamping who/when."""
    return _move_quote(
        conn,
        actor,
        quote_id,
        from_statuses=("proposed",),
        to_status="approved",
        action="press.quote_approve",
        extra={"approved_by": actor, "approved_at": _moment(at)},
    )


def reject_quote(conn: sqlite3.Connection, actor: str, quote_id: int) -> dict[str, Any]:
    """Reject a proposed quote."""
    return _move_quote(
        conn,
        actor,
        quote_id,
        from_statuses=("proposed",),
        to_status="rejected",
        action="press.quote_reject",
    )


def use_quote(
    conn: sqlite3.Connection, actor: str, quote_id: int, *, used_in: str
) -> dict[str, Any]:
    """Put an approved quote into use, recording where it ran."""
    return _move_quote(
        conn,
        actor,
        quote_id,
        from_statuses=("approved",),
        to_status="in_use",
        action="press.quote_use",
        extra={"used_in": clean_text(used_in, "used_in", max_length=200)},
    )


def retire_quote(conn: sqlite3.Connection, actor: str, quote_id: int) -> dict[str, Any]:
    """Retire an approved or in-use quote."""
    return _move_quote(
        conn,
        actor,
        quote_id,
        from_statuses=("approved", "in_use"),
        to_status="retired",
        action="press.quote_retire",
    )


def quote_sheet(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """Approved/in-use quotes for a production, best stars first."""
    production = productions.get_production(conn, production_code)
    rows = conn.execute(
        """
        SELECT q.id FROM pull_quotes q
          JOIN critic_reviews r ON r.id = q.review_id
          JOIN press_invitations i ON i.id = r.invitation_id
          JOIN performances pf ON pf.id = i.performance_id
         WHERE pf.production_id = ? AND q.status IN ('approved', 'in_use')
           AND r.status = 'published'
         ORDER BY r.rating_half IS NULL, r.rating_half DESC, q.id
        """,
        (production["id"],),
    ).fetchall()
    return [_quote_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def _percent(part: int, whole: int) -> float | None:
    return None if whole == 0 else round(part * 100.0 / whole, 1)


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Press-night outcome for one production: funnel, stars, breaches."""
    production = productions.get_production(conn, production_code)
    invitations = list_invitations(conn, production_code=production_code)
    by_status: dict[str, int] = {}
    for invitation in invitations:
        by_status[invitation["status"]] = by_status.get(invitation["status"], 0) + 1
    reviews = [
        review
        for review in list_reviews(conn, production_code=production_code)
        if review["status"] == "published"
    ]
    rated = [int(r["rating_half"]) for r in reviews if r["rating_half"] is not None]
    verdicts: dict[str, int] = {}
    for review in reviews:
        verdicts[review["verdict"]] = verdicts.get(review["verdict"], 0) + 1
    answered = sum(by_status.get(s, 0) for s in ("accepted", "declined", "attended", "no_show"))
    accepted = sum(by_status.get(s, 0) for s in ("accepted", "attended", "no_show"))
    attended = by_status.get("attended", 0)
    return {
        "production_code": production["code"],
        "title": production["title"],
        "invitations": len(invitations),
        "by_status": by_status,
        "response_rate_pct": _percent(answered, answered + by_status.get("invited", 0)),
        "attendance_rate_pct": _percent(attended, accepted),
        "no_show_rate_pct": _percent(by_status.get("no_show", 0), accepted),
        "reviews": len(reviews),
        "average_stars": None if not rated else round(sum(rated) / len(rated) / 2, 2),
        "verdicts": verdicts,
        "embargo_breaches": sum(1 for r in reviews if r["embargo_breached"]),
        "live_quotes": len(quote_sheet(conn, production_code)),
    }


def outlet_report(conn: sqlite3.Connection, outlet_code: str) -> dict[str, Any]:
    """An outlet's track record: attendance, stars, embargo discipline."""
    outlet = get_outlet(conn, outlet_code)
    rows = conn.execute(
        """
        SELECT i.status, COUNT(*) AS n FROM press_invitations i
          JOIN press_contacts c ON c.id = i.contact_id
         WHERE c.outlet_id = ? GROUP BY i.status
        """,
        (outlet["id"],),
    ).fetchall()
    by_status = {str(row["status"]): int(row["n"]) for row in rows}
    reviews = list_reviews(conn, outlet_code=outlet_code, status="published")
    rated = [int(r["rating_half"]) for r in reviews if r["rating_half"] is not None]
    accepted = sum(by_status.get(s, 0) for s in ("accepted", "attended", "no_show"))
    return {
        "outlet_code": outlet["code"],
        "outlet_name": outlet["name"],
        "reach_tier": outlet["reach_tier"],
        "invitations": sum(by_status.values()),
        "by_status": by_status,
        "attendance_rate_pct": _percent(by_status.get("attended", 0), accepted),
        "no_shows": by_status.get("no_show", 0),
        "reviews": len(reviews),
        "average_stars": None if not rated else round(sum(rated) / len(rated) / 2, 2),
        "embargo_breaches": sum(1 for r in reviews if r["embargo_breached"]),
    }


def embargo_breaches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every review published inside its embargo, earliest first."""
    rows = conn.execute(
        "SELECT id FROM critic_reviews WHERE embargo_breached = 1 ORDER BY published_at, id"
    ).fetchall()
    return [_review_view(conn, int(row["id"])) for row in rows]


__all__ = [
    "CONTACT_ROLES",
    "INVITATION_STATUSES",
    "OUTLET_KINDS",
    "QUOTE_STATUSES",
    "REACH_TIERS",
    "VERDICTS",
    "add_contact",
    "add_outlet",
    "approve_quote",
    "attend_invitation",
    "cancel_invitation",
    "chase_list",
    "embargo_breaches",
    "get_allocation",
    "get_contact",
    "get_invitation",
    "get_outlet",
    "get_quote",
    "get_review",
    "invite",
    "list_contacts",
    "list_invitations",
    "list_outlets",
    "list_reviews",
    "no_show_invitation",
    "outlet_report",
    "production_report",
    "propose_quote",
    "quote_sheet",
    "record_review",
    "reject_quote",
    "respond_invitation",
    "retire_quote",
    "retract_review",
    "set_allocation",
    "set_contact_status",
    "set_outlet_status",
    "use_quote",
]
