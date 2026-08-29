"""Charity and board governance: trustees, meetings, filings, risks.

A **trustee** serves a fixed term in a role (chair, vice-chair,
treasurer, secretary, or plain trustee); officer roles are held by at
most one serving trustee at a time, terms are capped by a
reappointment limit, and retirement rotation is reported from term
end dates. **Committees** carry their own quorum rule -- a fraction
of the eligible body with an absolute floor -- and **meetings** of
the full board (no committee) or of one committee snapshot the
serving count and quorum required when they are held, so a later
appointment cannot rewrite whether a past meeting was quorate.

**Agenda items** are proposed and seconded by two different trustees
who are present and unconflicted. A trustee is conflicted on an item
when an active **declaration of interest** names the item directly
or names its counterparty organisation for the meeting date;
conflicted trustees are removed from the eligible voters, the vote
counts can never exceed that eligible pool, and the eligible pool
itself must still meet quorum. Ordinary resolutions pass on a simple
majority of votes cast; special-majority items need two thirds.

**Statutory filings** compute their deadline from the period end
(annual return and accounts ten months on, tax return twelve,
trustee notification thirty days) and price lateness on an escalating
penalty scale in integer USD cents. **Risks** score likelihood times
impact, optionally carry a residual score after mitigation, and go
overdue when their review date passes while still live.

Reports cover board composition and rotation, attendance and quorum
rates, filings due or overdue, the top risks, and a digest.
"""

from __future__ import annotations

import calendar
import math
import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    choice,
    clean_code,
    clean_email,
    clean_text,
    parse_date,
    parse_datetime,
    require_actor,
)

TRUSTEE_ROLES = ("chair", "vice_chair", "treasurer", "secretary", "trustee")
OFFICER_ROLES = ("chair", "vice_chair", "treasurer", "secretary")
TRUSTEE_STATUSES = ("serving", "retired", "resigned", "removed")
COMMITTEE_KINDS = ("finance", "audit", "artistic", "nominations", "remuneration", "other")
COMMITTEE_STATUSES = ("active", "dissolved")
MEMBER_ROLES = ("chair", "member")
MEETING_STATUSES = ("scheduled", "held", "cancelled")
ATTENDANCE_KINDS = ("present", "apologies", "absent")
AGENDA_KINDS = ("decision", "discussion", "information")
AGENDA_STATUSES = ("proposed", "passed", "rejected", "deferred", "withdrawn", "noted")
INTEREST_STATUSES = ("active", "withdrawn")
FILING_KINDS = ("annual_return", "annual_accounts", "tax_return", "trustee_notification")
FILING_STATUSES = ("pending", "filed")
RISK_CATEGORIES = (
    "financial",
    "operational",
    "compliance",
    "reputational",
    "safeguarding",
    "artistic",
    "other",
)
RISK_STATUSES = ("open", "mitigating", "accepted", "closed")
LIVE_RISK_STATUSES = ("open", "mitigating")
# Board quorum: half the serving trustees, at least three.
BOARD_QUORUM_BP = 5000
BOARD_QUORUM_MINIMUM = 3
MAX_TERM_YEARS = 5
# Months after the period end each filing falls due; the trustee
# notification is day-based instead.
FILING_MONTHS = {"annual_return": 10, "annual_accounts": 10, "tax_return": 12}
FILING_DAYS = {"trustee_notification": 30}
# (late-days ceiling, penalty cents); the last band is unbounded.
PENALTY_BANDS = ((30, 15_000), (90, 37_500), (180, 75_000), (10**9, 150_000))


# ----------------------------------------------------------------- helpers


def _add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    clamped = min(day.day, calendar.monthrange(year, month)[1])
    return date(year, month, clamped)


def filing_due_on(kind: str, period_ends_on: str) -> date:
    """The statutory deadline for one filing kind and period end."""
    choice(kind, FILING_KINDS, "kind")
    period_end = parse_date(period_ends_on, "period_ends_on")
    if kind in FILING_DAYS:
        return period_end + timedelta(days=FILING_DAYS[kind])
    return _add_months(period_end, FILING_MONTHS[kind])


def late_penalty_cents(late_days: int) -> int:
    """Escalating late-filing penalty for a number of late days."""
    if late_days <= 0:
        return 0
    for ceiling, penalty in PENALTY_BANDS:
        if late_days <= ceiling:
            return penalty
    raise ValidationError("late_days is out of range", code="out_of_range")


def risk_band(score: int) -> str:
    """Band a 1-25 likelihood-times-impact score."""
    bounded_int(score, "score", minimum=1, maximum=25)
    if score >= 20:
        return "extreme"
    if score >= 12:
        return "high"
    if score >= 6:
        return "medium"
    return "low"


def quorum_for(eligible: int, quorum_bp: int, quorum_minimum: int) -> int:
    """Quorum for an eligible body: fraction of it, with a floor.

    The floor never exceeds the body itself, so a two-person
    committee with a floor of three is quorate with both present
    rather than never.
    """
    bounded_int(eligible, "eligible", minimum=0, maximum=1000)
    if eligible == 0:
        return quorum_minimum
    fraction = math.ceil(eligible * quorum_bp / 10_000)
    return min(eligible, max(quorum_minimum, fraction))


def _trustee_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, (SELECT COUNT(*) FROM gov_committee_members m"
        "   WHERE m.trustee_id = t.id AND m.left_on IS NULL) AS committees,"
        " (SELECT COUNT(*) FROM gov_interests i"
        "   WHERE i.trustee_id = t.id AND i.status = 'active') AS active_interests,"
        " (SELECT COUNT(*) FROM gov_risks r"
        "   WHERE r.owner_id = t.id AND r.status IN ('open', 'mitigating')) AS live_risks"
        " FROM gov_trustees t WHERE t.code = ?",
        (clean_code(code, "trustee code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"trustee {code} not found", code="trustee_not_found")
    return dict(row)


def _committee_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, (SELECT COUNT(*) FROM gov_committee_members m"
        "   WHERE m.committee_id = c.id AND m.left_on IS NULL) AS members,"
        " (SELECT t.code FROM gov_committee_members m"
        "   JOIN gov_trustees t ON t.id = m.trustee_id"
        "   WHERE m.committee_id = c.id AND m.left_on IS NULL"
        "   AND m.member_role = 'chair') AS chair_code"
        " FROM gov_committees c WHERE c.code = ?",
        (clean_code(code, "committee code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"committee {code} not found", code="committee_not_found")
    return dict(row)


def _meeting_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, c.code AS committee_code, c.name AS committee_name,"
        " c.quorum_bp AS committee_quorum_bp,"
        " c.quorum_minimum AS committee_quorum_minimum,"
        " (SELECT COUNT(*) FROM gov_attendance a"
        "   WHERE a.meeting_id = m.id AND a.attendance = 'present') AS present,"
        " (SELECT COUNT(*) FROM gov_attendance a"
        "   WHERE a.meeting_id = m.id AND a.attendance = 'apologies') AS apologies,"
        " (SELECT COUNT(*) FROM gov_attendance a"
        "   WHERE a.meeting_id = m.id AND a.attendance = 'absent') AS absent,"
        " (SELECT COUNT(*) FROM gov_agenda_items i"
        "   WHERE i.meeting_id = m.id) AS agenda_items"
        " FROM gov_meetings m"
        " LEFT JOIN gov_committees c ON c.id = m.committee_id"
        " WHERE m.code = ?",
        (clean_code(code, "meeting code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"meeting {code} not found", code="meeting_not_found")
    return dict(row)


def _agenda_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, m.code AS meeting_code, m.status AS meeting_status,"
        " m.scheduled_at AS meeting_at, m.quorum_required,"
        " p.code AS proposer_code, s.code AS seconder_code"
        " FROM gov_agenda_items i"
        " JOIN gov_meetings m ON m.id = i.meeting_id"
        " LEFT JOIN gov_trustees p ON p.id = i.proposer_id"
        " LEFT JOIN gov_trustees s ON s.id = i.seconder_id"
        " WHERE i.code = ?",
        (clean_code(code, "agenda item code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"agenda item {code} not found", code="agenda_item_not_found")
    return dict(row)


def _interest_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, t.code AS trustee_code, t.name AS trustee_name,"
        " a.code AS agenda_item_code"
        " FROM gov_interests i JOIN gov_trustees t ON t.id = i.trustee_id"
        " LEFT JOIN gov_agenda_items a ON a.id = i.agenda_item_id"
        " WHERE i.code = ?",
        (clean_code(code, "interest code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"interest {code} not found", code="interest_not_found")
    return dict(row)


def _filing_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM gov_filings WHERE code = ?", (clean_code(code, "filing code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"filing {code} not found", code="filing_not_found")
    return dict(row)


def _risk_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, t.code AS owner_code, t.name AS owner_name"
        " FROM gov_risks r JOIN gov_trustees t ON t.id = r.owner_id"
        " WHERE r.code = ?",
        (clean_code(code, "risk code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"risk {code} not found", code="risk_not_found")
    return dict(row)


def _serving_on(conn: sqlite3.Connection, on: date) -> list[dict[str, Any]]:
    """Trustees whose term covers ``on`` and who had not left by then."""
    rows = conn.execute(
        "SELECT * FROM gov_trustees WHERE appointed_on <= ?"
        " AND term_ends_on >= ? AND (left_on IS NULL OR left_on > ?)"
        " ORDER BY role, name, code",
        (on.isoformat(), on.isoformat(), on.isoformat()),
    ).fetchall()
    return rows_list(list(rows))


def _eligible_for_meeting(
    conn: sqlite3.Connection, meeting: dict[str, Any], on: date
) -> list[dict[str, Any]]:
    """Trustees entitled to sit in ``meeting`` on ``on``.

    The full board is every serving trustee; a committee is its
    active members who are also serving trustees on the day.
    """
    serving = {int(t["id"]): t for t in _serving_on(conn, on)}
    if meeting["committee_id"] is None:
        return list(serving.values())
    rows = conn.execute(
        "SELECT trustee_id FROM gov_committee_members"
        " WHERE committee_id = ? AND joined_on <= ?"
        " AND (left_on IS NULL OR left_on > ?)",
        (meeting["committee_id"], on.isoformat(), on.isoformat()),
    ).fetchall()
    return [serving[int(r["trustee_id"])] for r in rows if int(r["trustee_id"]) in serving]


def _quorum_rule(meeting: dict[str, Any]) -> tuple[int, int]:
    if meeting["committee_id"] is None:
        return BOARD_QUORUM_BP, BOARD_QUORUM_MINIMUM
    return int(meeting["committee_quorum_bp"]), int(meeting["committee_quorum_minimum"])


def _present_ids(conn: sqlite3.Connection, meeting_id: int) -> set[int]:
    rows = conn.execute(
        "SELECT trustee_id FROM gov_attendance" " WHERE meeting_id = ? AND attendance = 'present'",
        (meeting_id,),
    ).fetchall()
    return {int(row["trustee_id"]) for row in rows}


def conflicted_trustee_ids(conn: sqlite3.Connection, item: dict[str, Any]) -> set[int]:
    """Trustees barred from voting on one agenda item.

    A trustee is conflicted when an active declaration names this
    item, or names the item's counterparty organisation and covers
    the meeting date.
    """
    meeting_day = parse_datetime(str(item["meeting_at"]), "scheduled_at").date()
    rows = conn.execute(
        "SELECT trustee_id, agenda_item_id, organisation, declared_on,"
        " valid_until_on FROM gov_interests WHERE status = 'active'",
    ).fetchall()
    conflicted: set[int] = set()
    counterparty = str(item["counterparty"]).strip().lower()
    for row in rows:
        if row["agenda_item_id"] is not None and int(row["agenda_item_id"]) == int(item["id"]):
            conflicted.add(int(row["trustee_id"]))
            continue
        if not counterparty or str(row["organisation"]).strip().lower() != counterparty:
            continue
        declared = parse_date(str(row["declared_on"]), "declared_on")
        valid_until = row["valid_until_on"]
        if declared <= meeting_day and (
            valid_until is None or parse_date(str(valid_until), "valid_until_on") >= meeting_day
        ):
            conflicted.add(int(row["trustee_id"]))
    return conflicted


# ---------------------------------------------------------------- trustees


def _check_term(appointed: date, term_ends: date) -> None:
    if term_ends <= appointed:
        raise ValidationError("term_ends_on must fall after appointed_on", code="bad_term_dates")
    if term_ends > _add_months(appointed, MAX_TERM_YEARS * 12):
        raise ValidationError(
            f"a single term may not exceed {MAX_TERM_YEARS} years", code="term_too_long"
        )


def appoint_trustee(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    email: str,
    appointed_on: str,
    term_ends_on: str,
    role: str = "trustee",
    independent: bool = True,
    terms_served: int = 1,
    max_terms: int = 3,
    skills: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Appoint a serving trustee for one term.

    Officer roles (chair, vice-chair, treasurer, secretary) are held
    by one serving trustee at a time and one email may hold one
    serving seat; a term is at most five years and the terms already
    served may not exceed the reappointment limit.
    """
    actor = require_actor(actor)
    trustee_code = clean_code(code, "trustee code")
    choice(role, TRUSTEE_ROLES, "role")
    bounded_int(terms_served, "terms_served", minimum=1, maximum=20)
    bounded_int(max_terms, "max_terms", minimum=1, maximum=20)
    if terms_served > max_terms:
        raise ValidationError(
            "terms_served may not exceed the reappointment limit max_terms",
            code="reappointment_limit",
        )
    appointed = parse_date(appointed_on, "appointed_on")
    term_ends = parse_date(term_ends_on, "term_ends_on")
    _check_term(appointed, term_ends)
    clean_mail = clean_email(email, "email")
    with mutate(conn):
        if conn.execute("SELECT id FROM gov_trustees WHERE code = ?", (trustee_code,)).fetchone():
            raise ConflictError(f"trustee {trustee_code} already exists", code="trustee_exists")
        if conn.execute(
            "SELECT id FROM gov_trustees WHERE status = 'serving'" " AND lower(email) = lower(?)",
            (clean_mail,),
        ).fetchone():
            raise ConflictError(
                f"{clean_mail} already holds a serving seat", code="trustee_email_exists"
            )
        if role in OFFICER_ROLES:
            holder = conn.execute(
                "SELECT code FROM gov_trustees WHERE status = 'serving' AND role = ?",
                (role,),
            ).fetchone()
            if holder is not None:
                raise ConflictError(
                    f"{holder['code']} already serves as {role}", code="officer_role_taken"
                )
        cursor = conn.execute(
            "INSERT INTO gov_trustees (code, name, email, role, independent,"
            " appointed_on, term_ends_on, terms_served, max_terms, skills, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                trustee_code,
                clean_text(name, "name"),
                clean_mail,
                role,
                1 if independent else 0,
                appointed.isoformat(),
                term_ends.isoformat(),
                terms_served,
                max_terms,
                clean_text(skills, "skills", max_length=500, allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.trustee_appoint",
            "gov_trustee",
            int(cursor.lastrowid or 0),
            {"code": trustee_code, "role": role, "term_ends_on": term_ends.isoformat()},
        )
    return get_trustee(conn, trustee_code)


def get_trustee(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One trustee, with term position against ``as_of`` when given."""
    trustee = _trustee_record(conn, code)
    trustee["independent"] = bool(trustee["independent"])
    trustee["terms_remaining"] = int(trustee["max_terms"]) - int(trustee["terms_served"])
    trustee["rotation_due"] = trustee["terms_remaining"] == 0
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        term_ends = parse_date(str(trustee["term_ends_on"]), "term_ends_on")
        trustee["days_of_term_left"] = (term_ends - on).days
        trustee["serving_on_as_of"] = any(
            int(t["id"]) == int(trustee["id"]) for t in _serving_on(conn, on)
        )
    return trustee


def list_trustees(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    role: str | None = None,
) -> list[dict[str, Any]]:
    """Trustees in role then name order, optionally filtered."""
    if status is not None:
        choice(status, TRUSTEE_STATUSES, "status")
    if role is not None:
        choice(role, TRUSTEE_ROLES, "role")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if role is not None:
        clauses.append("role = ?")
        params.append(role)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM gov_trustees {where} ORDER BY role, name, code", params
    ).fetchall()
    return [get_trustee(conn, str(row["code"])) for row in rows]


def reappoint_trustee(
    conn: sqlite3.Connection, actor: str, code: str, *, new_term_ends_on: str
) -> dict[str, Any]:
    """Extend a serving trustee into a further term, within the limit.

    The new term runs from the day after the current term ends and
    may itself last at most five years; a trustee who has served
    their maximum terms must retire by rotation instead.
    """
    actor = require_actor(actor)
    with mutate(conn):
        trustee = _trustee_record(conn, code)
        if trustee["status"] != "serving":
            raise StateError(
                f"trustee {trustee['code']} is {trustee['status']}; only a serving"
                " trustee can be reappointed",
                code="trustee_not_serving",
            )
        if int(trustee["terms_served"]) >= int(trustee["max_terms"]):
            raise StateError(
                f"trustee {trustee['code']} has served {trustee['terms_served']} of"
                f" {trustee['max_terms']} terms and must retire by rotation",
                code="reappointment_limit",
            )
        current_end = parse_date(str(trustee["term_ends_on"]), "term_ends_on")
        new_end = parse_date(new_term_ends_on, "new_term_ends_on")
        _check_term(current_end + timedelta(days=1), new_end)
        conn.execute(
            "UPDATE gov_trustees SET term_ends_on = ?, terms_served = terms_served + 1"
            " WHERE id = ?",
            (new_end.isoformat(), trustee["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.trustee_reappoint",
            "gov_trustee",
            int(trustee["id"]),
            {
                "code": trustee["code"],
                "from_term_ends_on": trustee["term_ends_on"],
                "to_term_ends_on": new_end.isoformat(),
                "terms_served": int(trustee["terms_served"]) + 1,
            },
        )
    return get_trustee(conn, code)


def set_trustee_role(conn: sqlite3.Connection, actor: str, code: str, role: str) -> dict[str, Any]:
    """Move a serving trustee to another role, keeping officers unique."""
    actor = require_actor(actor)
    choice(role, TRUSTEE_ROLES, "role")
    with mutate(conn):
        trustee = _trustee_record(conn, code)
        if trustee["status"] != "serving":
            raise StateError(
                f"trustee {trustee['code']} is {trustee['status']}", code="trustee_not_serving"
            )
        if role == trustee["role"]:
            raise StateError(
                f"trustee {trustee['code']} already serves as {role}", code="no_transition"
            )
        if role in OFFICER_ROLES:
            holder = conn.execute(
                "SELECT code FROM gov_trustees WHERE status = 'serving'"
                " AND role = ? AND id <> ?",
                (role, trustee["id"]),
            ).fetchone()
            if holder is not None:
                raise ConflictError(
                    f"{holder['code']} already serves as {role}", code="officer_role_taken"
                )
        conn.execute("UPDATE gov_trustees SET role = ? WHERE id = ?", (role, trustee["id"]))
        audit.record(
            conn,
            actor,
            "governance.trustee_role",
            "gov_trustee",
            int(trustee["id"]),
            {"code": trustee["code"], "from": trustee["role"], "to": role},
        )
    return get_trustee(conn, code)


def leave_trustee(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Retire, resign or remove a serving trustee, freeing their seat.

    Committee memberships end on the same day; live risks they own
    must be handed over first so nothing is left ownerless.
    """
    actor = require_actor(actor)
    choice(status, TRUSTEE_STATUSES, "status")
    if status == "serving":
        raise ValidationError("status must record a departure", code="bad_choice")
    with mutate(conn):
        trustee = _trustee_record(conn, code)
        if trustee["status"] != "serving":
            raise StateError(
                f"trustee {trustee['code']} is already {trustee['status']}",
                code="trustee_not_serving",
            )
        left = parse_date(on, "on")
        if left < parse_date(str(trustee["appointed_on"]), "appointed_on"):
            raise ValidationError("on must not precede appointed_on", code="bad_leave_date")
        if int(trustee["live_risks"]) > 0:
            raise StateError(
                f"trustee {trustee['code']} owns {trustee['live_risks']} live risk(s);"
                " hand them over first",
                code="trustee_owns_risks",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE gov_trustees SET status = ?, left_on = ?, leave_reason = ? WHERE id = ?",
            (status, left.isoformat(), clean_reason, trustee["id"]),
        )
        conn.execute(
            "UPDATE gov_committee_members SET left_on = ?"
            " WHERE trustee_id = ? AND left_on IS NULL AND joined_on <= ?",
            (left.isoformat(), trustee["id"], left.isoformat()),
        )
        audit.record(
            conn,
            actor,
            "governance.trustee_leave",
            "gov_trustee",
            int(trustee["id"]),
            {"code": trustee["code"], "to": status, "on": left.isoformat()},
        )
    return get_trustee(conn, code)


# -------------------------------------------------------------- committees


def create_committee(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str = "other",
    quorum_bp: int = 5000,
    quorum_minimum: int = 2,
    notes: str = "",
) -> dict[str, Any]:
    """Register a board committee with its own quorum rule."""
    actor = require_actor(actor)
    committee_code = clean_code(code, "committee code")
    choice(kind, COMMITTEE_KINDS, "kind")
    bounded_int(quorum_bp, "quorum_bp", minimum=1, maximum=10_000)
    bounded_int(quorum_minimum, "quorum_minimum", minimum=1, maximum=100)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM gov_committees WHERE code = ?", (committee_code,)
        ).fetchone():
            raise ConflictError(
                f"committee {committee_code} already exists", code="committee_exists"
            )
        cursor = conn.execute(
            "INSERT INTO gov_committees (code, name, kind, quorum_bp,"
            " quorum_minimum, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                committee_code,
                clean_text(name, "name"),
                kind,
                quorum_bp,
                quorum_minimum,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.committee_create",
            "gov_committee",
            int(cursor.lastrowid or 0),
            {"code": committee_code, "kind": kind, "quorum_bp": quorum_bp},
        )
    return get_committee(conn, committee_code)


def get_committee(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One committee with its active membership."""
    committee = _committee_record(conn, code)
    rows = conn.execute(
        "SELECT t.code AS trustee_code, t.name AS trustee_name, t.role AS board_role,"
        " m.member_role, m.joined_on FROM gov_committee_members m"
        " JOIN gov_trustees t ON t.id = m.trustee_id"
        " WHERE m.committee_id = ? AND m.left_on IS NULL"
        " ORDER BY m.member_role, t.name, t.code",
        (committee["id"],),
    ).fetchall()
    committee["membership"] = rows_list(list(rows))
    committee["quorum_now"] = quorum_for(
        int(committee["members"]), int(committee["quorum_bp"]), int(committee["quorum_minimum"])
    )
    return committee


def list_committees(
    conn: sqlite3.Connection, *, status: str | None = None, kind: str | None = None
) -> list[dict[str, Any]]:
    """Committees in name order, optionally filtered."""
    if status is not None:
        choice(status, COMMITTEE_STATUSES, "status")
    if kind is not None:
        choice(kind, COMMITTEE_KINDS, "kind")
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
        f"SELECT code FROM gov_committees {where} ORDER BY name, code", params
    ).fetchall()
    return [get_committee(conn, str(row["code"])) for row in rows]


def add_committee_member(
    conn: sqlite3.Connection,
    actor: str,
    committee_code: str,
    trustee_code: str,
    *,
    joined_on: str,
    member_role: str = "member",
) -> dict[str, Any]:
    """Seat a serving trustee on an active committee (one chair)."""
    actor = require_actor(actor)
    choice(member_role, MEMBER_ROLES, "member_role")
    with mutate(conn):
        committee = _committee_record(conn, committee_code)
        if committee["status"] != "active":
            raise StateError(
                f"committee {committee['code']} is dissolved", code="committee_dissolved"
            )
        trustee = _trustee_record(conn, trustee_code)
        if trustee["status"] != "serving":
            raise StateError(
                f"trustee {trustee['code']} is {trustee['status']}", code="trustee_not_serving"
            )
        joined = parse_date(joined_on, "joined_on")
        if joined < parse_date(str(trustee["appointed_on"]), "appointed_on"):
            raise ValidationError(
                "joined_on must not precede the trustee's appointment", code="bad_join_date"
            )
        if conn.execute(
            "SELECT id FROM gov_committee_members WHERE committee_id = ?"
            " AND trustee_id = ? AND left_on IS NULL",
            (committee["id"], trustee["id"]),
        ).fetchone():
            raise ConflictError(
                f"{trustee['code']} already sits on {committee['code']}",
                code="member_exists",
            )
        if member_role == "chair" and committee["chair_code"]:
            raise ConflictError(
                f"{committee['chair_code']} already chairs {committee['code']}",
                code="committee_chair_taken",
            )
        cursor = conn.execute(
            "INSERT INTO gov_committee_members (committee_id, trustee_id,"
            " member_role, joined_on) VALUES (?, ?, ?, ?)",
            (committee["id"], trustee["id"], member_role, joined.isoformat()),
        )
        audit.record(
            conn,
            actor,
            "governance.committee_member_add",
            "gov_committee",
            int(committee["id"]),
            {
                "committee": committee["code"],
                "trustee": trustee["code"],
                "member_role": member_role,
                "member_id": int(cursor.lastrowid or 0),
            },
        )
    return get_committee(conn, committee_code)


def remove_committee_member(
    conn: sqlite3.Connection,
    actor: str,
    committee_code: str,
    trustee_code: str,
    *,
    on: str,
) -> dict[str, Any]:
    """End a trustee's active seat on a committee."""
    actor = require_actor(actor)
    with mutate(conn):
        committee = _committee_record(conn, committee_code)
        trustee = _trustee_record(conn, trustee_code)
        left = parse_date(on, "on")
        row = conn.execute(
            "SELECT id, joined_on FROM gov_committee_members"
            " WHERE committee_id = ? AND trustee_id = ? AND left_on IS NULL",
            (committee["id"], trustee["id"]),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"{trustee['code']} does not sit on {committee['code']}",
                code="member_not_found",
            )
        if left < parse_date(str(row["joined_on"]), "joined_on"):
            raise ValidationError("on must not precede joined_on", code="bad_leave_date")
        conn.execute(
            "UPDATE gov_committee_members SET left_on = ? WHERE id = ?",
            (left.isoformat(), row["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.committee_member_remove",
            "gov_committee",
            int(committee["id"]),
            {"committee": committee["code"], "trustee": trustee["code"], "on": on},
        )
    return get_committee(conn, committee_code)


def dissolve_committee(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Dissolve a committee, ending memberships and cancelling meetings."""
    actor = require_actor(actor)
    with mutate(conn):
        committee = _committee_record(conn, code)
        if committee["status"] != "active":
            raise StateError(
                f"committee {committee['code']} is already dissolved",
                code="committee_dissolved",
            )
        dissolved = parse_date(on, "on")
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE gov_committees SET status = 'dissolved', dissolved_on = ?,"
            " dissolve_reason = ? WHERE id = ?",
            (dissolved.isoformat(), clean_reason, committee["id"]),
        )
        conn.execute(
            "UPDATE gov_committee_members SET left_on = ?"
            " WHERE committee_id = ? AND left_on IS NULL AND joined_on <= ?",
            (dissolved.isoformat(), committee["id"], dissolved.isoformat()),
        )
        conn.execute(
            "UPDATE gov_meetings SET status = 'cancelled', cancel_reason = ?"
            " WHERE committee_id = ? AND status = 'scheduled'",
            (f"committee dissolved: {clean_reason}", committee["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.committee_dissolve",
            "gov_committee",
            int(committee["id"]),
            {"code": committee["code"], "on": on},
        )
    return get_committee(conn, code)


# ---------------------------------------------------------------- meetings


def schedule_meeting(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    scheduled_at: str,
    committee_code: str | None = None,
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a board meeting, or a committee meeting when named."""
    actor = require_actor(actor)
    meeting_code = clean_code(code, "meeting code")
    when = parse_datetime(scheduled_at, "scheduled_at")
    committee = None
    with mutate(conn):
        if committee_code is not None:
            committee = _committee_record(conn, committee_code)
            if committee["status"] != "active":
                raise StateError(
                    f"committee {committee['code']} is dissolved", code="committee_dissolved"
                )
        if conn.execute("SELECT id FROM gov_meetings WHERE code = ?", (meeting_code,)).fetchone():
            raise ConflictError(f"meeting {meeting_code} already exists", code="meeting_exists")
        cursor = conn.execute(
            "INSERT INTO gov_meetings (code, committee_id, title, scheduled_at,"
            " location, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                meeting_code,
                None if committee is None else committee["id"],
                clean_text(title, "title"),
                when.strftime("%Y-%m-%dT%H:%M"),
                clean_text(location, "location", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.meeting_schedule",
            "gov_meeting",
            int(cursor.lastrowid or 0),
            {
                "code": meeting_code,
                "committee": None if committee is None else committee["code"],
                "scheduled_at": when.strftime("%Y-%m-%dT%H:%M"),
            },
        )
    return get_meeting(conn, meeting_code)


def get_meeting(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One meeting with attendance, quorum position and agenda."""
    meeting = _meeting_record(conn, code)
    rows = conn.execute(
        "SELECT t.code AS trustee_code, t.name AS trustee_name, a.attendance, a.note"
        " FROM gov_attendance a JOIN gov_trustees t ON t.id = a.trustee_id"
        " WHERE a.meeting_id = ? ORDER BY a.attendance, t.name, t.code",
        (meeting["id"],),
    ).fetchall()
    meeting["attendance"] = rows_list(list(rows))
    day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
    if meeting["status"] == "scheduled":
        eligible = _eligible_for_meeting(conn, meeting, day)
        bp, minimum = _quorum_rule(meeting)
        meeting["serving_count"] = len(eligible)
        meeting["quorum_required"] = quorum_for(len(eligible), bp, minimum)
    meeting["quorate"] = int(meeting["present"]) >= int(meeting["quorum_required"] or 0)
    meeting["body"] = meeting["committee_code"] or "BOARD"
    return meeting


def list_meetings(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    committee_code: str | None = None,
) -> list[dict[str, Any]]:
    """Meetings in schedule order, optionally filtered."""
    if status is not None:
        choice(status, MEETING_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if committee_code is not None:
        clauses.append("committee_id = ?")
        params.append(_committee_record(conn, committee_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM gov_meetings {where} ORDER BY scheduled_at, code", params
    ).fetchall()
    return [get_meeting(conn, str(row["code"])) for row in rows]


def record_attendance(
    conn: sqlite3.Connection,
    actor: str,
    meeting_code: str,
    trustee_code: str,
    attendance: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    """Record (or correct) one eligible trustee's attendance.

    Only trustees entitled to sit in the meeting on its date may be
    recorded, and the record freezes once minutes are approved.
    """
    actor = require_actor(actor)
    choice(attendance, ATTENDANCE_KINDS, "attendance")
    with mutate(conn):
        meeting = _meeting_record(conn, meeting_code)
        if meeting["status"] == "cancelled":
            raise StateError(f"meeting {meeting['code']} is cancelled", code="meeting_cancelled")
        if meeting["minutes_approved_on"]:
            raise StateError(
                f"minutes of {meeting['code']} are approved; attendance is frozen",
                code="minutes_approved",
            )
        trustee = _trustee_record(conn, trustee_code)
        day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
        eligible = {int(t["id"]) for t in _eligible_for_meeting(conn, meeting, day)}
        if int(trustee["id"]) not in eligible:
            raise ConflictError(
                f"{trustee['code']} is not entitled to sit in {meeting['code']}"
                f" on {day.isoformat()}",
                code="trustee_not_eligible",
            )
        conn.execute(
            "INSERT INTO gov_attendance (meeting_id, trustee_id, attendance, note)"
            " VALUES (?, ?, ?, ?)"
            " ON CONFLICT (meeting_id, trustee_id)"
            " DO UPDATE SET attendance = excluded.attendance, note = excluded.note",
            (
                meeting["id"],
                trustee["id"],
                attendance,
                clean_text(note, "note", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.meeting_attendance",
            "gov_meeting",
            int(meeting["id"]),
            {
                "meeting": meeting["code"],
                "trustee": trustee["code"],
                "attendance": attendance,
            },
        )
    return get_meeting(conn, meeting_code)


def hold_meeting(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Mark a meeting held, snapshotting serving count and quorum.

    Holding needs at least one eligible trustee; whether the meeting
    was quorate is judged from attendance against the snapshot, and
    decisions are refused while it is not.
    """
    actor = require_actor(actor)
    with mutate(conn):
        meeting = _meeting_record(conn, code)
        if meeting["status"] != "scheduled":
            raise StateError(
                f"meeting {meeting['code']} is {meeting['status']}", code="bad_meeting_transition"
            )
        held = parse_date(on, "on")
        day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
        if held < day:
            raise ValidationError(
                "a meeting cannot be held before its scheduled date", code="held_before_schedule"
            )
        eligible = _eligible_for_meeting(conn, meeting, day)
        if not eligible:
            raise StateError(
                f"no trustees are entitled to sit in {meeting['code']} on {day.isoformat()}",
                code="no_eligible_trustees",
            )
        bp, minimum = _quorum_rule(meeting)
        quorum = quorum_for(len(eligible), bp, minimum)
        conn.execute(
            "UPDATE gov_meetings SET status = 'held', held_on = ?,"
            " serving_count = ?, quorum_required = ? WHERE id = ?",
            (held.isoformat(), len(eligible), quorum, meeting["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.meeting_hold",
            "gov_meeting",
            int(meeting["id"]),
            {
                "code": meeting["code"],
                "serving_count": len(eligible),
                "quorum_required": quorum,
                "present": int(meeting["present"]),
            },
        )
    return get_meeting(conn, code)


def cancel_meeting(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled meeting; proposed agenda items are withdrawn."""
    actor = require_actor(actor)
    with mutate(conn):
        meeting = _meeting_record(conn, code)
        if meeting["status"] != "scheduled":
            raise StateError(
                f"meeting {meeting['code']} is {meeting['status']}; only a scheduled"
                " meeting can cancel",
                code="bad_meeting_transition",
            )
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE gov_meetings SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
            (clean_reason, meeting["id"]),
        )
        meeting_day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
        conn.execute(
            "UPDATE gov_agenda_items SET status = 'withdrawn',"
            " decided_on = ?, decision_note = ?"
            " WHERE meeting_id = ? AND status = 'proposed'",
            (
                meeting_day.isoformat(),
                f"meeting cancelled: {clean_reason}",
                meeting["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.meeting_cancel",
            "gov_meeting",
            int(meeting["id"]),
            {"code": meeting["code"], "reason": clean_reason},
        )
    return get_meeting(conn, code)


def approve_minutes(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Approve a held meeting's minutes, freezing its record.

    Every agenda item must be settled first, so minutes never
    approve a decision still outstanding.
    """
    actor = require_actor(actor)
    with mutate(conn):
        meeting = _meeting_record(conn, code)
        if meeting["status"] != "held":
            raise StateError(
                f"meeting {meeting['code']} is {meeting['status']}; minutes need a" " held meeting",
                code="bad_meeting_transition",
            )
        if meeting["minutes_approved_on"]:
            raise StateError(
                f"minutes of {meeting['code']} are already approved", code="minutes_approved"
            )
        approved = parse_date(on, "on")
        if approved < parse_date(str(meeting["held_on"]), "held_on"):
            raise ValidationError(
                "minutes cannot be approved before the meeting was held",
                code="minutes_before_meeting",
            )
        outstanding = conn.execute(
            "SELECT COUNT(*) AS n FROM gov_agenda_items"
            " WHERE meeting_id = ? AND status = 'proposed'",
            (meeting["id"],),
        ).fetchone()
        if int(outstanding["n"]) > 0:
            raise StateError(
                f"{outstanding['n']} agenda item(s) are still proposed",
                code="agenda_outstanding",
            )
        conn.execute(
            "UPDATE gov_meetings SET minutes_approved_on = ? WHERE id = ?",
            (approved.isoformat(), meeting["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.meeting_minutes",
            "gov_meeting",
            int(meeting["id"]),
            {"code": meeting["code"], "on": on},
        )
    return get_meeting(conn, code)


# ------------------------------------------------------------- agenda items


def add_agenda_item(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    meeting_code: str,
    title: str,
    kind: str = "decision",
    counterparty: str = "",
    proposer_code: str | None = None,
    seconder_code: str | None = None,
    special_majority: bool = False,
) -> dict[str, Any]:
    """Add an agenda item to a scheduled or held meeting.

    A decision item needs a proposer and a different seconder, both
    entitled to sit in the meeting; discussion and information items
    may carry neither.
    """
    actor = require_actor(actor)
    item_code = clean_code(code, "agenda item code")
    choice(kind, AGENDA_KINDS, "kind")
    with mutate(conn):
        meeting = _meeting_record(conn, meeting_code)
        if meeting["status"] == "cancelled":
            raise StateError(f"meeting {meeting['code']} is cancelled", code="meeting_cancelled")
        if meeting["minutes_approved_on"]:
            raise StateError(f"minutes of {meeting['code']} are approved", code="minutes_approved")
        proposer = _trustee_record(conn, proposer_code) if proposer_code else None
        seconder = _trustee_record(conn, seconder_code) if seconder_code else None
        if kind == "decision" and (proposer is None or seconder is None):
            raise ValidationError(
                "a decision item needs both a proposer and a seconder",
                code="proposer_seconder_required",
            )
        if proposer is not None and seconder is not None and proposer["id"] == seconder["id"]:
            raise ValidationError(
                "proposer and seconder must be different trustees",
                code="proposer_is_seconder",
            )
        day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
        eligible = {int(t["id"]) for t in _eligible_for_meeting(conn, meeting, day)}
        for person, label in ((proposer, "proposer"), (seconder, "seconder")):
            if person is not None and int(person["id"]) not in eligible:
                raise ConflictError(
                    f"{label} {person['code']} is not entitled to sit in"
                    f" {meeting['code']} on {day.isoformat()}",
                    code="trustee_not_eligible",
                )
        if conn.execute("SELECT id FROM gov_agenda_items WHERE code = ?", (item_code,)).fetchone():
            raise ConflictError(
                f"agenda item {item_code} already exists", code="agenda_item_exists"
            )
        cursor = conn.execute(
            "INSERT INTO gov_agenda_items (code, meeting_id, title, kind,"
            " counterparty, proposer_id, seconder_id, special_majority)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item_code,
                meeting["id"],
                clean_text(title, "title"),
                kind,
                clean_text(counterparty, "counterparty", allow_empty=True),
                None if proposer is None else proposer["id"],
                None if seconder is None else seconder["id"],
                1 if special_majority else 0,
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.agenda_add",
            "gov_agenda_item",
            int(cursor.lastrowid or 0),
            {"code": item_code, "meeting": meeting["code"], "kind": kind},
        )
    return get_agenda_item(conn, item_code)


def get_agenda_item(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One agenda item with its conflicted trustees named."""
    item = _agenda_record(conn, code)
    item["special_majority"] = bool(item["special_majority"])
    conflicted = conflicted_trustee_ids(conn, item)
    codes = []
    for trustee_id in sorted(conflicted):
        row = conn.execute("SELECT code FROM gov_trustees WHERE id = ?", (trustee_id,)).fetchone()
        if row is not None:
            codes.append(str(row["code"]))
    item["conflicted_codes"] = codes
    return item


def list_agenda_items(
    conn: sqlite3.Connection,
    *,
    meeting_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Agenda items in meeting order, optionally filtered."""
    if status is not None:
        choice(status, AGENDA_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if meeting_code is not None:
        clauses.append("meeting_id = ?")
        params.append(_meeting_record(conn, meeting_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM gov_agenda_items {where} ORDER BY id", params).fetchall()
    return [get_agenda_item(conn, str(row["code"])) for row in rows]


def decide_agenda_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    votes_for: int,
    votes_against: int,
    abstentions: int,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Vote a decision item at its held, quorate meeting.

    Conflicted trustees are struck from the eligible pool: the pool
    must still meet quorum, proposer and seconder must be present and
    unconflicted, and the ballots cast may not exceed the pool. The
    outcome is computed, never asserted: simple majority of votes
    cast, or two thirds for a special-majority item; a tie fails.
    """
    actor = require_actor(actor)
    bounded_int(votes_for, "votes_for", minimum=0, maximum=1000)
    bounded_int(votes_against, "votes_against", minimum=0, maximum=1000)
    bounded_int(abstentions, "abstentions", minimum=0, maximum=1000)
    with mutate(conn):
        item = _agenda_record(conn, code)
        if item["kind"] != "decision":
            raise StateError(
                f"agenda item {item['code']} is {item['kind']}; only a decision"
                " item is voted on",
                code="not_a_decision",
            )
        if item["status"] != "proposed":
            raise StateError(
                f"agenda item {item['code']} is already {item['status']}",
                code="bad_agenda_transition",
            )
        meeting = _meeting_record(conn, str(item["meeting_code"]))
        if meeting["status"] != "held":
            raise StateError(
                f"meeting {meeting['code']} is {meeting['status']}; decisions need"
                " a held meeting",
                code="meeting_not_held",
            )
        if meeting["minutes_approved_on"]:
            raise StateError(f"minutes of {meeting['code']} are approved", code="minutes_approved")
        decided = parse_date(on, "on")
        if decided < parse_date(str(meeting["held_on"]), "held_on"):
            raise ValidationError(
                "a decision cannot predate the meeting", code="decision_before_meeting"
            )
        present = _present_ids(conn, int(meeting["id"]))
        quorum = int(meeting["quorum_required"] or 0)
        if len(present) < quorum:
            raise StateError(
                f"meeting {meeting['code']} was not quorate: {len(present)} present,"
                f" quorum {quorum}",
                code="meeting_not_quorate",
            )
        conflicted = conflicted_trustee_ids(conn, item)
        for label, person_id in (
            ("proposer", item["proposer_id"]),
            ("seconder", item["seconder_id"]),
        ):
            if person_id is None:
                raise StateError(
                    f"agenda item {item['code']} has no {label}", code="proposer_seconder_required"
                )
            if int(person_id) in conflicted:
                raise ConflictError(
                    f"the {label} is conflicted on {item['code']} and cannot move it",
                    code="trustee_conflicted",
                )
            if int(person_id) not in present:
                raise ConflictError(
                    f"the {label} was not present at {meeting['code']}",
                    code="proposer_not_present",
                )
        eligible = present - conflicted
        if len(eligible) < quorum:
            raise StateError(
                f"only {len(eligible)} unconflicted trustee(s) present on"
                f" {item['code']}; quorum is {quorum}",
                code="meeting_not_quorate",
            )
        ballots = votes_for + votes_against + abstentions
        if ballots > len(eligible):
            raise ConflictError(
                f"{ballots} ballots exceed the {len(eligible)} eligible voters"
                f" on {item['code']}",
                code="too_many_ballots",
            )
        if votes_for + votes_against == 0:
            raise ValidationError(
                "a decision needs at least one vote cast for or against", code="no_votes_cast"
            )
        if item["special_majority"]:
            passed = votes_for > votes_against and votes_for * 3 >= (votes_for + votes_against) * 2
        else:
            passed = votes_for > votes_against
        status = "passed" if passed else "rejected"
        conn.execute(
            "UPDATE gov_agenda_items SET status = ?, votes_for = ?,"
            " votes_against = ?, abstentions = ?, eligible_voters = ?,"
            " decided_on = ?, decision_note = ? WHERE id = ?",
            (
                status,
                votes_for,
                votes_against,
                abstentions,
                len(eligible),
                decided.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                item["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.agenda_decide",
            "gov_agenda_item",
            int(item["id"]),
            {
                "code": item["code"],
                "status": status,
                "votes_for": votes_for,
                "votes_against": votes_against,
                "abstentions": abstentions,
                "eligible_voters": len(eligible),
            },
        )
    return get_agenda_item(conn, code)


def settle_agenda_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Defer or withdraw a proposed item, or note a non-decision item."""
    actor = require_actor(actor)
    choice(status, ("deferred", "withdrawn", "noted"), "status")
    with mutate(conn):
        item = _agenda_record(conn, code)
        if item["status"] != "proposed":
            raise StateError(
                f"agenda item {item['code']} is already {item['status']}",
                code="bad_agenda_transition",
            )
        if status == "noted" and item["kind"] == "decision":
            raise StateError(
                "a decision item is voted on, deferred or withdrawn, not noted",
                code="not_a_decision",
            )
        meeting = _meeting_record(conn, str(item["meeting_code"]))
        if meeting["status"] == "cancelled":
            raise StateError(f"meeting {meeting['code']} is cancelled", code="meeting_cancelled")
        settled = parse_date(on, "on")
        conn.execute(
            "UPDATE gov_agenda_items SET status = ?, decided_on = ?,"
            " decision_note = ? WHERE id = ?",
            (
                status,
                settled.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                item["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.agenda_settle",
            "gov_agenda_item",
            int(item["id"]),
            {"code": item["code"], "status": status, "on": on},
        )
    return get_agenda_item(conn, code)


# ---------------------------------------------------------------- interests


def declare_interest(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    trustee_code: str,
    organisation: str,
    nature: str,
    declared_on: str,
    valid_until_on: str | None = None,
    agenda_item_code: str | None = None,
) -> dict[str, Any]:
    """Enter a declaration of interest in the register.

    A declaration either stands generally against an organisation
    (blocking votes on items naming it as counterparty while it
    covers the meeting date) or names one agenda item directly.
    """
    actor = require_actor(actor)
    interest_code = clean_code(code, "interest code")
    with mutate(conn):
        trustee = _trustee_record(conn, trustee_code)
        declared = parse_date(declared_on, "declared_on")
        valid_until = (
            parse_date(valid_until_on, "valid_until_on") if valid_until_on is not None else None
        )
        if valid_until is not None and valid_until < declared:
            raise ValidationError(
                "valid_until_on must not precede declared_on", code="bad_interest_dates"
            )
        item = _agenda_record(conn, agenda_item_code) if agenda_item_code else None
        if conn.execute("SELECT id FROM gov_interests WHERE code = ?", (interest_code,)).fetchone():
            raise ConflictError(f"interest {interest_code} already exists", code="interest_exists")
        cursor = conn.execute(
            "INSERT INTO gov_interests (code, trustee_id, agenda_item_id,"
            " organisation, nature, declared_on, valid_until_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                interest_code,
                trustee["id"],
                None if item is None else item["id"],
                clean_text(organisation, "organisation"),
                clean_text(nature, "nature", max_length=500),
                declared.isoformat(),
                None if valid_until is None else valid_until.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.interest_declare",
            "gov_interest",
            int(cursor.lastrowid or 0),
            {
                "code": interest_code,
                "trustee": trustee["code"],
                "organisation": organisation,
                "agenda_item": None if item is None else item["code"],
            },
        )
    return get_interest(conn, interest_code)


def get_interest(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One declaration of interest."""
    return _interest_record(conn, code)


def list_interests(
    conn: sqlite3.Connection,
    *,
    trustee_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """The register of interests, newest declarations last."""
    if status is not None:
        choice(status, INTEREST_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if trustee_code is not None:
        clauses.append("i.trustee_id = ?")
        params.append(_trustee_record(conn, trustee_code)["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.code FROM gov_interests i" f" {where} ORDER BY i.declared_on, i.code",
        params,
    ).fetchall()
    return [get_interest(conn, str(row["code"])) for row in rows]


def withdraw_interest(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Withdraw a declaration; it stops blocking votes from then on."""
    actor = require_actor(actor)
    with mutate(conn):
        interest = _interest_record(conn, code)
        if interest["status"] != "active":
            raise StateError(
                f"interest {interest['code']} is already withdrawn", code="interest_withdrawn"
            )
        withdrawn = parse_date(on, "on")
        if withdrawn < parse_date(str(interest["declared_on"]), "declared_on"):
            raise ValidationError("on must not precede declared_on", code="bad_interest_dates")
        clean_reason = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE gov_interests SET status = 'withdrawn', withdrawn_on = ?,"
            " withdraw_reason = ? WHERE id = ?",
            (withdrawn.isoformat(), clean_reason, interest["id"]),
        )
        audit.record(
            conn,
            actor,
            "governance.interest_withdraw",
            "gov_interest",
            int(interest["id"]),
            {"code": interest["code"], "on": on},
        )
    return get_interest(conn, code)


# ----------------------------------------------------------------- filings


def _filing_view(filing: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    view = dict(filing)
    if as_of is not None:
        due = parse_date(str(filing["due_on"]), "due_on")
        view["days_until_due"] = (due - as_of).days
        view["overdue"] = filing["status"] == "pending" and due < as_of
        view["days_overdue"] = max(0, (as_of - due).days) if view["overdue"] else 0
        view["penalty_if_filed_cents"] = (
            late_penalty_cents(view["days_overdue"]) if view["overdue"] else 0
        )
    return view


def create_filing(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    period_ends_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Open a statutory filing; its deadline is computed, not typed.

    One filing of each kind per period end, so the same annual
    return cannot be opened twice under different codes.
    """
    actor = require_actor(actor)
    filing_code = clean_code(code, "filing code")
    due = filing_due_on(kind, period_ends_on)
    period_end = parse_date(period_ends_on, "period_ends_on")
    with mutate(conn):
        if conn.execute("SELECT id FROM gov_filings WHERE code = ?", (filing_code,)).fetchone():
            raise ConflictError(f"filing {filing_code} already exists", code="filing_exists")
        existing = conn.execute(
            "SELECT code FROM gov_filings WHERE kind = ? AND period_ends_on = ?",
            (kind, period_end.isoformat()),
        ).fetchone()
        if existing is not None:
            raise ConflictError(
                f"{existing['code']} already covers the {kind} for the period"
                f" ending {period_end.isoformat()}",
                code="filing_period_exists",
            )
        cursor = conn.execute(
            "INSERT INTO gov_filings (code, kind, period_ends_on, due_on, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                filing_code,
                kind,
                period_end.isoformat(),
                due.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.filing_create",
            "gov_filing",
            int(cursor.lastrowid or 0),
            {"code": filing_code, "kind": kind, "due_on": due.isoformat()},
        )
    return get_filing(conn, filing_code)


def get_filing(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One filing, with overdue position against ``as_of`` when given."""
    return _filing_view(_filing_record(conn, code), parse_date(as_of, "as_of") if as_of else None)


def list_filings(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Filings in deadline order, optionally filtered."""
    if status is not None:
        choice(status, FILING_STATUSES, "status")
    if kind is not None:
        choice(kind, FILING_KINDS, "kind")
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
        f"SELECT code FROM gov_filings {where} ORDER BY due_on, code", params
    ).fetchall()
    return [get_filing(conn, str(row["code"]), as_of=as_of) for row in rows]


def file_filing(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    filed_on: str,
    reference: str,
) -> dict[str, Any]:
    """Mark a filing submitted, pricing any lateness on the scale."""
    actor = require_actor(actor)
    with mutate(conn):
        filing = _filing_record(conn, code)
        if filing["status"] != "pending":
            raise StateError(
                f"filing {filing['code']} is already filed", code="filing_already_filed"
            )
        filed = parse_date(filed_on, "filed_on")
        if filed <= parse_date(str(filing["period_ends_on"]), "period_ends_on"):
            raise ValidationError(
                "a filing cannot be submitted on or before its period end",
                code="filed_before_period_end",
            )
        due = parse_date(str(filing["due_on"]), "due_on")
        late_days = max(0, (filed - due).days)
        penalty = late_penalty_cents(late_days)
        conn.execute(
            "UPDATE gov_filings SET status = 'filed', filed_on = ?, reference = ?,"
            " late_days = ?, penalty_cents = ? WHERE id = ?",
            (
                filed.isoformat(),
                clean_text(reference, "reference"),
                late_days,
                penalty,
                filing["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.filing_file",
            "gov_filing",
            int(filing["id"]),
            {
                "code": filing["code"],
                "filed_on": filed.isoformat(),
                "late_days": late_days,
                "penalty_cents": penalty,
            },
        )
    return get_filing(conn, code)


# ------------------------------------------------------------------- risks


def _risk_view(risk: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    view = dict(risk)
    score = int(risk["likelihood"]) * int(risk["impact"])
    view["score"] = score
    view["band"] = risk_band(score)
    if risk["residual_likelihood"] is not None:
        residual = int(risk["residual_likelihood"]) * int(risk["residual_impact"])
        view["residual_score"] = residual
        view["residual_band"] = risk_band(residual)
    else:
        view["residual_score"] = None
        view["residual_band"] = None
    view["effective_score"] = view["residual_score"] if view["residual_score"] else score
    if as_of is not None:
        review_due = parse_date(str(risk["review_due_on"]), "review_due_on")
        view["review_overdue"] = risk["status"] in LIVE_RISK_STATUSES and review_due < as_of
        view["days_review_overdue"] = (as_of - review_due).days if view["review_overdue"] else 0
    return view


def _check_scores(
    likelihood: int,
    impact: int,
    residual_likelihood: int | None,
    residual_impact: int | None,
) -> None:
    bounded_int(likelihood, "likelihood", minimum=1, maximum=5)
    bounded_int(impact, "impact", minimum=1, maximum=5)
    if (residual_likelihood is None) != (residual_impact is None):
        raise ValidationError(
            "residual likelihood and impact are given together or not at all",
            code="residual_pair_required",
        )
    if residual_likelihood is not None and residual_impact is not None:
        bounded_int(residual_likelihood, "residual_likelihood", minimum=1, maximum=5)
        bounded_int(residual_impact, "residual_impact", minimum=1, maximum=5)
        if residual_likelihood * residual_impact > likelihood * impact:
            raise ValidationError(
                "the residual score may not exceed the inherent score",
                code="residual_above_inherent",
            )


def create_risk(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    owner_code: str,
    likelihood: int,
    impact: int,
    review_due_on: str,
    category: str = "operational",
    mitigation: str = "",
    residual_likelihood: int | None = None,
    residual_impact: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Enter a risk owned by a serving trustee, scored 1-5 by 1-5."""
    actor = require_actor(actor)
    risk_code = clean_code(code, "risk code")
    choice(category, RISK_CATEGORIES, "category")
    _check_scores(likelihood, impact, residual_likelihood, residual_impact)
    with mutate(conn):
        owner = _trustee_record(conn, owner_code)
        if owner["status"] != "serving":
            raise StateError(
                f"risk owner {owner['code']} is {owner['status']}", code="trustee_not_serving"
            )
        review_due = parse_date(review_due_on, "review_due_on")
        status = "mitigating" if mitigation.strip() else "open"
        if conn.execute("SELECT id FROM gov_risks WHERE code = ?", (risk_code,)).fetchone():
            raise ConflictError(f"risk {risk_code} already exists", code="risk_exists")
        cursor = conn.execute(
            "INSERT INTO gov_risks (code, title, category, likelihood, impact,"
            " residual_likelihood, residual_impact, owner_id, mitigation, status,"
            " review_due_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                risk_code,
                clean_text(title, "title"),
                category,
                likelihood,
                impact,
                residual_likelihood,
                residual_impact,
                owner["id"],
                clean_text(mitigation, "mitigation", max_length=1000, allow_empty=True),
                status,
                review_due.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.risk_create",
            "gov_risk",
            int(cursor.lastrowid or 0),
            {
                "code": risk_code,
                "owner": owner["code"],
                "score": likelihood * impact,
                "status": status,
            },
        )
    return get_risk(conn, risk_code)


def get_risk(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One risk with inherent and residual scores."""
    return _risk_view(_risk_record(conn, code), parse_date(as_of, "as_of") if as_of else None)


def list_risks(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    owner_code: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Risks worst-first by effective score, optionally filtered."""
    if status is not None:
        choice(status, RISK_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    if owner_code is not None:
        clauses.append("r.owner_id = ?")
        params.append(_trustee_record(conn, owner_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT r.code FROM gov_risks r {where}", params).fetchall()
    risks = [get_risk(conn, str(row["code"]), as_of=as_of) for row in rows]
    return sorted(risks, key=lambda r: (-int(r["effective_score"]), str(r["code"])))


def review_risk(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    next_review_due_on: str,
    likelihood: int | None = None,
    impact: int | None = None,
    residual_likelihood: int | None = None,
    residual_impact: int | None = None,
    mitigation: str | None = None,
) -> dict[str, Any]:
    """Review a live risk: rescore it and set the next review date."""
    actor = require_actor(actor)
    with mutate(conn):
        risk = _risk_record(conn, code)
        if risk["status"] not in LIVE_RISK_STATUSES:
            raise StateError(
                f"risk {risk['code']} is {risk['status']}; only a live risk is reviewed",
                code="risk_not_live",
            )
        reviewed = parse_date(on, "on")
        next_due = parse_date(next_review_due_on, "next_review_due_on")
        if next_due <= reviewed:
            raise ValidationError(
                "next_review_due_on must fall after the review date", code="bad_review_dates"
            )
        new_likelihood = int(risk["likelihood"]) if likelihood is None else likelihood
        new_impact = int(risk["impact"]) if impact is None else impact
        new_residual_likelihood = (
            risk["residual_likelihood"] if residual_likelihood is None else residual_likelihood
        )
        new_residual_impact = (
            risk["residual_impact"] if residual_impact is None else residual_impact
        )
        _check_scores(
            new_likelihood,
            new_impact,
            None if new_residual_likelihood is None else int(new_residual_likelihood),
            None if new_residual_impact is None else int(new_residual_impact),
        )
        new_mitigation = (
            str(risk["mitigation"])
            if mitigation is None
            else clean_text(mitigation, "mitigation", max_length=1000, allow_empty=True)
        )
        status = "mitigating" if new_mitigation else "open"
        conn.execute(
            "UPDATE gov_risks SET likelihood = ?, impact = ?,"
            " residual_likelihood = ?, residual_impact = ?, mitigation = ?,"
            " status = ?, last_reviewed_on = ?, review_due_on = ? WHERE id = ?",
            (
                new_likelihood,
                new_impact,
                new_residual_likelihood,
                new_residual_impact,
                new_mitigation,
                status,
                reviewed.isoformat(),
                next_due.isoformat(),
                risk["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "governance.risk_review",
            "gov_risk",
            int(risk["id"]),
            {
                "code": risk["code"],
                "score": new_likelihood * new_impact,
                "next_review_due_on": next_due.isoformat(),
            },
        )
    return get_risk(conn, code)


def hand_over_risk(
    conn: sqlite3.Connection, actor: str, code: str, *, owner_code: str
) -> dict[str, Any]:
    """Move a live risk to another serving trustee."""
    actor = require_actor(actor)
    with mutate(conn):
        risk = _risk_record(conn, code)
        if risk["status"] not in LIVE_RISK_STATUSES:
            raise StateError(f"risk {risk['code']} is {risk['status']}", code="risk_not_live")
        owner = _trustee_record(conn, owner_code)
        if owner["status"] != "serving":
            raise StateError(
                f"risk owner {owner['code']} is {owner['status']}", code="trustee_not_serving"
            )
        if int(owner["id"]) == int(risk["owner_id"]):
            raise StateError(f"{owner['code']} already owns {risk['code']}", code="no_transition")
        conn.execute("UPDATE gov_risks SET owner_id = ? WHERE id = ?", (owner["id"], risk["id"]))
        audit.record(
            conn,
            actor,
            "governance.risk_hand_over",
            "gov_risk",
            int(risk["id"]),
            {"code": risk["code"], "from": risk["owner_code"], "to": owner["code"]},
        )
    return get_risk(conn, code)


def close_risk(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Close a risk, or accept it formally with a reason."""
    actor = require_actor(actor)
    choice(status, ("accepted", "closed"), "status")
    with mutate(conn):
        risk = _risk_record(conn, code)
        if risk["status"] not in LIVE_RISK_STATUSES:
            raise StateError(f"risk {risk['code']} is {risk['status']}", code="risk_not_live")
        when = parse_date(on, "on")
        clean_reason = clean_text(reason, "reason", max_length=500)
        if status == "closed":
            conn.execute(
                "UPDATE gov_risks SET status = 'closed', closed_on = ?,"
                " close_reason = ?, last_reviewed_on = ? WHERE id = ?",
                (when.isoformat(), clean_reason, when.isoformat(), risk["id"]),
            )
        else:
            conn.execute(
                "UPDATE gov_risks SET status = 'accepted', close_reason = ?,"
                " last_reviewed_on = ? WHERE id = ?",
                (clean_reason, when.isoformat(), risk["id"]),
            )
        audit.record(
            conn,
            actor,
            "governance.risk_close",
            "gov_risk",
            int(risk["id"]),
            {"code": risk["code"], "status": status, "on": on},
        )
    return get_risk(conn, code)


# ----------------------------------------------------------------- reports


def board_composition(
    conn: sqlite3.Connection, *, as_of: str, expiring_within_days: int = 180
) -> dict[str, Any]:
    """Serving board on a date: roles, independence, rotation."""
    bounded_int(expiring_within_days, "expiring_within_days", minimum=0, maximum=3650)
    on = parse_date(as_of, "as_of")
    serving = _serving_on(conn, on)
    by_role: dict[str, int] = {}
    for trustee in serving:
        by_role[str(trustee["role"])] = by_role.get(str(trustee["role"]), 0) + 1
    independent = sum(1 for t in serving if int(t["independent"]))
    horizon = on + timedelta(days=expiring_within_days)
    expiring = []
    for trustee in serving:
        term_ends = parse_date(str(trustee["term_ends_on"]), "term_ends_on")
        if term_ends <= horizon:
            expiring.append(
                {
                    "code": trustee["code"],
                    "name": trustee["name"],
                    "role": trustee["role"],
                    "term_ends_on": trustee["term_ends_on"],
                    "days_left": (term_ends - on).days,
                    "terms_served": int(trustee["terms_served"]),
                    "max_terms": int(trustee["max_terms"]),
                    "rotation_due": int(trustee["terms_served"]) >= int(trustee["max_terms"]),
                }
            )
    expiring.sort(key=lambda row: (str(row["term_ends_on"]), str(row["code"])))
    officers_missing = [role for role in OFFICER_ROLES if by_role.get(role, 0) == 0]
    return {
        "as_of": on.isoformat(),
        "serving": len(serving),
        "by_role": by_role,
        "independent": independent,
        "independent_bp": (independent * 10_000 // len(serving)) if serving else 0,
        "quorum_required": quorum_for(len(serving), BOARD_QUORUM_BP, BOARD_QUORUM_MINIMUM),
        "officers_missing": officers_missing,
        "expiring_within_days": expiring_within_days,
        "terms_expiring": expiring,
        "rotation_due": [row for row in expiring if row["rotation_due"]],
    }


def attendance_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Attendance and quorum rates across every held meeting."""
    meetings = list_meetings(conn, status="held")
    quorate = sum(1 for m in meetings if m["quorate"])
    per_trustee: dict[str, dict[str, Any]] = {}
    for meeting in meetings:
        day = parse_datetime(str(meeting["scheduled_at"]), "scheduled_at").date()
        record = _meeting_record(conn, str(meeting["code"]))
        for trustee in _eligible_for_meeting(conn, record, day):
            entry = per_trustee.setdefault(
                str(trustee["code"]),
                {
                    "trustee_code": trustee["code"],
                    "trustee_name": trustee["name"],
                    "eligible_meetings": 0,
                    "present": 0,
                    "apologies": 0,
                    "absent": 0,
                    "unrecorded": 0,
                },
            )
            entry["eligible_meetings"] += 1
        for row in meeting["attendance"]:
            found: dict[str, Any] | None = per_trustee.get(str(row["trustee_code"]))
            if found is not None:
                found[str(row["attendance"])] += 1
    rows = []
    for entry in per_trustee.values():
        recorded = entry["present"] + entry["apologies"] + entry["absent"]
        entry["unrecorded"] = entry["eligible_meetings"] - recorded
        entry["attendance_bp"] = (
            entry["present"] * 10_000 // entry["eligible_meetings"]
            if entry["eligible_meetings"]
            else 0
        )
        rows.append(entry)
    rows.sort(key=lambda row: (int(row["attendance_bp"]), str(row["trustee_code"])))
    return {
        "held_meetings": len(meetings),
        "quorate_meetings": quorate,
        "quorum_bp": (quorate * 10_000 // len(meetings)) if meetings else 0,
        "by_trustee": rows,
    }


def filings_report(
    conn: sqlite3.Connection, *, as_of: str, due_within_days: int = 90
) -> dict[str, Any]:
    """Pending filings due soon or overdue, and penalties paid."""
    bounded_int(due_within_days, "due_within_days", minimum=0, maximum=3650)
    on = parse_date(as_of, "as_of")
    filings = list_filings(conn, as_of=as_of)
    pending = [f for f in filings if f["status"] == "pending"]
    overdue = [f for f in pending if f["overdue"]]
    due_soon = [
        f for f in pending if not f["overdue"] and int(f["days_until_due"]) <= due_within_days
    ]
    filed = [f for f in filings if f["status"] == "filed"]
    return {
        "as_of": on.isoformat(),
        "pending": len(pending),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "due_within_days": due_within_days,
        "due_soon": due_soon,
        "filed": len(filed),
        "filed_late": sum(1 for f in filed if int(f["late_days"]) > 0),
        "penalties_paid_cents": sum(int(f["penalty_cents"]) for f in filed),
        "penalty_exposure_cents": sum(int(f["penalty_if_filed_cents"]) for f in overdue),
    }


def risks_report(conn: sqlite3.Connection, *, as_of: str, top: int = 10) -> dict[str, Any]:
    """Live risks by band, the worst of them, and overdue reviews."""
    bounded_int(top, "top", minimum=1, maximum=100)
    parse_date(as_of, "as_of")
    live = [r for r in list_risks(conn, as_of=as_of) if r["status"] in LIVE_RISK_STATUSES]
    by_band: dict[str, int] = {}
    for risk in live:
        band = str(risk["residual_band"] or risk["band"])
        by_band[band] = by_band.get(band, 0) + 1
    overdue = [r for r in live if r["review_overdue"]]
    return {
        "as_of": as_of,
        "live_risks": len(live),
        "by_band": by_band,
        "top_risks": live[:top],
        "review_overdue": overdue,
        "review_overdue_count": len(overdue),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen governance position on a date."""
    board = board_composition(conn, as_of=as_of)
    filings = filings_report(conn, as_of=as_of)
    risks = risks_report(conn, as_of=as_of)
    meetings = list_meetings(conn)
    on = parse_date(as_of, "as_of")
    upcoming = [
        m
        for m in meetings
        if m["status"] == "scheduled"
        and parse_datetime(str(m["scheduled_at"]), "scheduled_at").date() >= on
    ]
    return {
        "as_of": as_of,
        "board": board,
        "filings": filings,
        "risks": risks,
        "meetings_by_status": {
            status: sum(1 for m in meetings if m["status"] == status) for status in MEETING_STATUSES
        },
        "upcoming_meetings": len(upcoming),
        "active_interests": len(list_interests(conn, status="active")),
        "attention_count": int(filings["overdue_count"])
        + int(risks["review_overdue_count"])
        + len(board["rotation_due"]),
    }
