"""Volunteer programme: register, onboarding, shifts, expenses.

Volunteers are their own register, distinct from the paid company in
``people`` and the paid front-of-house roster in ``foh``: nobody here
is on a contract and no FOH shift is duplicated. A **volunteer**
applies, is interviewed, is checked (a DBS/background check recorded
with its reference and expiry, plus two received references), is
trained (current safeguarding and fire-safety completions), and only
then goes ``active`` with an emergency contact and at least one role.
Suspension remembers where it came from; leaving cancels every future
sign-up; a leaver may rejoin at ``applied`` with history intact.

**Training courses** carry a validity in months (zero means the
completion never expires); a passed completion expires the day before
the same date that many months on, and only a completion current on
the shift date satisfies a requirement. **Opportunities** are shift
offers, linked to a performance or standalone, each with per-role
capacity and gates (check required, training kind, skill, minimum
age) and per-shift travel/meal expense caps in integer cents.

A **sign-up** is gated, in order, on: the opportunity being open and
inside its deadline, the volunteer being active, holding the role
(and any required skill, and the minimum age on the shift date), a
clear check in date on the shift date where the role requires one,
the required training being current on the shift date, no overlap
with another confirmed shift, the minimum rest either side of the
shift, and the volunteer's weekly-hours cap for the ISO week the
shift starts in. A full role waitlists on request; a freed place
promotes the earliest waitlisted volunteer who still passes every
gate. Attendance credits minutes (actual check-in/out, capped an
hour past the scheduled end); a no-show is two reliability strikes
and cancelling inside twenty-four hours is one, and three live
strikes inside 180 days suspend the volunteer automatically and
cancel their future sign-ups. **Expense claims** sit against an
attended shift, inside the per-kind cap counting every claim not
rejected, within thirty days, receipted above $25, approved by a
different actor than the submitter, then paid. Credited hours award
recognition **milestones** at 10/25/50/100/250/500 hours. Reports:
roster coverage per performance, the check/training expiry horizon,
hours per volunteer over a period, and reliability.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_email,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)

ROLES = (
    "usher",
    "box_office",
    "cloakroom",
    "programme_seller",
    "tour_guide",
    "access_host",
    "backstage",
    "costume",
    "props",
    "set_build",
    "archive",
    "education",
    "driver",
    "other",
)
SKILLS = (
    "first_aid",
    "sign_language",
    "languages",
    "driving",
    "sewing",
    "carpentry",
    "painting",
    "archiving",
    "teaching",
    "sound",
    "lighting",
    "cash_handling",
    "other",
)
STATUSES = (
    "applied",
    "interviewed",
    "checked",
    "trained",
    "active",
    "suspended",
    "left",
    "rejected",
)
CHECK_KINDS = (
    "dbs_basic",
    "dbs_standard",
    "dbs_enhanced",
    "background",
    "right_to_volunteer",
)
CHECK_STATUSES = ("not_started", "pending", "clear", "barred", "expired")
REFERENCE_STATUSES = ("requested", "received", "declined")
TRAINING_KINDS = (
    "safeguarding",
    "fire_safety",
    "first_aid",
    "manual_handling",
    "customer_service",
    "access_awareness",
    "food_hygiene",
    "other",
)
CORE_TRAINING_KINDS = ("safeguarding", "fire_safety")
COURSE_STATUSES = ("active", "retired")
COMPLETION_OUTCOMES = ("passed", "failed")
OPPORTUNITY_KINDS = (
    "performance",
    "event",
    "workshop",
    "tour",
    "maintenance",
    "fundraiser",
    "other",
)
OPPORTUNITY_STATUSES = ("draft", "open", "closed", "completed", "cancelled")
SIGNUP_STATUSES = ("signed_up", "waitlisted", "cancelled")
ATTENDANCE_OUTCOMES = ("attended", "late", "no_show", "excused")
EXPENSE_KINDS = ("travel", "meals", "other")
EXPENSE_STATUSES = ("submitted", "approved", "rejected", "paid")
MILESTONE_BADGES = (
    (10, "Debut"),
    (25, "House Regular"),
    (50, "Fifty Club"),
    (100, "Century"),
    (250, "Cornerstone"),
    (500, "House Legend"),
)
REQUIRED_REFERENCES = 2
NO_SHOW_STRIKES = 2
LATE_CANCEL_STRIKES = 1
LATE_CANCEL_HOURS = 24
STRIKE_LIMIT = 3
STRIKE_WINDOW_DAYS = 180
EXPENSE_WINDOW_DAYS = 30
RECEIPT_THRESHOLD_CENTS = 2_500
MAX_CAP_CENTS = 1_000_000
MAX_SHIFT_MINUTES = 16 * 60
CREDIT_GRACE_MINUTES = 60


def _choice(value: str, allowed: tuple[str, ...], field: str) -> str:
    if value not in allowed:
        raise ValidationError(f"{field} must be one of: {', '.join(allowed)}", code="bad_choice")
    return value


_MEMBERSHIP_TABLES = frozenset({("volunteer_roles", "role"), ("volunteer_skills", "skill")})

# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_LIST_FROM = frozenset(
    {
        "volunteer_expense_claims c JOIN volunteer_signups s ON s.id = c.signup_id",
        "volunteer_opportunities o",
        "volunteer_references",
        (
            "volunteer_signups s JOIN volunteer_opportunity_roles r ON r.id = "
            "s.opportunity_role_id JOIN volunteer_opportunities o ON o.id = "
            "r.opportunity_id"
        ),
        "volunteer_training_completions c JOIN volunteer_training_courses t ON t.id = c.course_id",
        "volunteer_training_courses",
        "volunteers v",
    }
)
_LIST_ORDERS = frozenset(
    {
        "c.completed_on DESC, c.id DESC",
        "c.submitted_on, c.id",
        "kind, code",
        "o.starts_at, o.code",
        "o.starts_at, s.id",
        "requested_on, id",
        "v.code",
    }
)
_LIST_ID_COLUMNS = frozenset({"c.id", "id", "o.id", "s.id", "v.id"})


def _list(
    conn: sqlite3.Connection,
    from_sql: str,
    clauses: list[str],
    params: list[Any],
    order: str,
    view: Callable[[int], dict[str, Any]],
    id_column: str = "id",
) -> list[dict[str, Any]]:
    """List through a view; identifiers allowlisted in records."""
    return records.list_views(
        conn,
        from_sql,
        clauses,
        params,
        order,
        view,
        allowed_from=_LIST_FROM,
        allowed_orders=_LIST_ORDERS,
        id_column=id_column,
        allowed_id_columns=_LIST_ID_COLUMNS,
    )


def _add_months(day: date, months: int) -> date:
    """Add calendar months, clamping the day to the target month."""
    total = day.year * 12 + (day.month - 1) + months
    year, month = divmod(total, 12)
    month += 1
    next_month = date(year + 1, 1, 1) if month == 12 else date(year, month + 1, 1)
    last_day = (next_month - timedelta(days=1)).day
    return date(year, month, min(day.day, last_day))


def _age_on(born: date, day: date) -> int:
    years = day.year - born.year
    if (day.month, day.day) < (born.month, born.day):
        years -= 1
    return years


def _minutes(start: datetime, end: datetime) -> int:
    return int((end - start).total_seconds()) // 60


# ------------------------------------------------------------------ register


def _roles_of(conn: sqlite3.Connection, volunteer_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT role FROM volunteer_roles WHERE volunteer_id = ? ORDER BY role",
        (volunteer_id,),
    ).fetchall()
    return [str(row["role"]) for row in rows]


def _skills_of(conn: sqlite3.Connection, volunteer_id: int) -> list[str]:
    rows = conn.execute(
        "SELECT skill FROM volunteer_skills WHERE volunteer_id = ? ORDER BY skill",
        (volunteer_id,),
    ).fetchall()
    return [str(row["skill"]) for row in rows]


def _credited_minutes(conn: sqlite3.Connection, volunteer_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(credited_minutes), 0) AS total FROM volunteer_signups"
        " WHERE volunteer_id = ? AND attendance IN ('attended', 'late')",
        (volunteer_id,),
    ).fetchone()
    return int(row["total"])


def _live_strikes(conn: sqlite3.Connection, volunteer_id: int, on: date) -> int:
    """Unvoided strikes from shifts starting inside the rolling window."""
    since = format_datetime(
        datetime(on.year, on.month, on.day) - timedelta(days=STRIKE_WINDOW_DAYS)
    )
    row = conn.execute(
        "SELECT COALESCE(SUM(s.strikes), 0) AS total FROM volunteer_signups s"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id"
        " WHERE s.volunteer_id = ? AND s.strike_voided = 0 AND o.starts_at >= ?",
        (volunteer_id, since),
    ).fetchone()
    return int(row["total"])


def _volunteer_view(conn: sqlite3.Connection, volunteer_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM volunteers WHERE id = ?", (volunteer_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"volunteer #{volunteer_id} does not exist", code="volunteer_not_found")
    view["roles"] = _roles_of(conn, volunteer_id)
    view["skills"] = _skills_of(conn, volunteer_id)
    refs = conn.execute(
        "SELECT status, COUNT(*) AS n FROM volunteer_references"
        " WHERE volunteer_id = ? GROUP BY status",
        (volunteer_id,),
    ).fetchall()
    counts = {str(r["status"]): int(r["n"]) for r in refs}
    view["references_received"] = counts.get("received", 0)
    view["references_requested"] = counts.get("requested", 0)
    view["credited_minutes"] = _credited_minutes(conn, volunteer_id)
    view["credited_hours"] = view["credited_minutes"] // 60
    badges = conn.execute(
        "SELECT badge FROM volunteer_milestones WHERE volunteer_id = ?" " ORDER BY threshold_hours",
        (volunteer_id,),
    ).fetchall()
    view["badges"] = [str(r["badge"]) for r in badges]
    return view


def get_volunteer(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one volunteer by code, with roles, skills and totals."""
    row = conn.execute(
        "SELECT id FROM volunteers WHERE code = ?", (clean_code(code, "volunteer code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"volunteer {code} does not exist", code="volunteer_not_found")
    return _volunteer_view(conn, int(row["id"]))


def apply_volunteer(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    full_name: str,
    email: str,
    applied_on: str,
    phone: str = "",
    date_of_birth: str | None = None,
    emergency_name: str = "",
    emergency_phone: str = "",
    emergency_relation: str = "",
    roles: tuple[str, ...] = (),
    skills: tuple[str, ...] = (),
    max_hours_per_week: int = 16,
    min_rest_hours: int = 11,
    notes: str = "",
) -> dict[str, Any]:
    """Register an application; onboarding gates come later."""
    volunteer_code = clean_code(code, "volunteer code")
    name = clean_text(full_name, "full_name", max_length=120)
    address = clean_email(email)
    applied = parse_date(applied_on, "applied_on")
    born = parse_date(date_of_birth, "date_of_birth") if date_of_birth else None
    if born is not None:
        if born >= applied:
            raise ValidationError("date_of_birth must precede applied_on", code="bad_range")
        if _age_on(born, applied) < 14:
            raise ValidationError("volunteers must be at least 14", code="under_age")
    chosen_roles = tuple(dict.fromkeys(_choice(r, ROLES, "role") for r in roles))
    chosen_skills = tuple(dict.fromkeys(_choice(s, SKILLS, "skill") for s in skills))
    weekly = bounded_int(max_hours_per_week, "max_hours_per_week", minimum=1, maximum=40)
    rest = bounded_int(min_rest_hours, "min_rest_hours", minimum=0, maximum=72)
    with mutate(conn):
        if conn.execute("SELECT id FROM volunteers WHERE code = ?", (volunteer_code,)).fetchone():
            raise ConflictError(
                f"volunteer {volunteer_code} already exists", code="volunteer_exists"
            )
        if conn.execute("SELECT id FROM volunteers WHERE email = ?", (address,)).fetchone():
            raise ConflictError(f"email {address} is already registered", code="email_taken")
        cursor = conn.execute(
            "INSERT INTO volunteers (code, full_name, email, phone, date_of_birth,"
            " emergency_name, emergency_phone, emergency_relation, status,"
            " applied_on, status_on, max_hours_per_week, min_rest_hours, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'applied', ?, ?, ?, ?, ?)",
            (
                volunteer_code,
                name,
                address,
                clean_text(phone, "phone", max_length=40, allow_empty=True),
                born.isoformat() if born else None,
                clean_text(emergency_name, "emergency_name", max_length=120, allow_empty=True),
                clean_text(emergency_phone, "emergency_phone", max_length=40, allow_empty=True),
                clean_text(
                    emergency_relation, "emergency_relation", max_length=60, allow_empty=True
                ),
                applied.isoformat(),
                applied.isoformat(),
                weekly,
                rest,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        volunteer_id = int(cursor.lastrowid or 0)
        for role in chosen_roles:
            conn.execute(
                "INSERT INTO volunteer_roles (volunteer_id, role) VALUES (?, ?)",
                (volunteer_id, role),
            )
        for skill in chosen_skills:
            conn.execute(
                "INSERT INTO volunteer_skills (volunteer_id, skill) VALUES (?, ?)",
                (volunteer_id, skill),
            )
        audit.record(
            conn,
            actor,
            "volunteers.apply",
            "volunteer",
            volunteer_id,
            {"code": volunteer_code, "roles": list(chosen_roles)},
        )
    return _volunteer_view(conn, volunteer_id)


def list_volunteers(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    role: str | None = None,
    skill: str | None = None,
) -> list[dict[str, Any]]:
    """List volunteers, optionally by status, role or skill."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("v.status = ?")
        params.append(_choice(status, STATUSES, "status"))
    if role is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM volunteer_roles r WHERE r.volunteer_id = v.id" " AND r.role = ?)"
        )
        params.append(_choice(role, ROLES, "role"))
    if skill is not None:
        clauses.append(
            "EXISTS (SELECT 1 FROM volunteer_skills s WHERE s.volunteer_id = v.id"
            " AND s.skill = ?)"
        )
        params.append(_choice(skill, SKILLS, "skill"))
    return _list(
        conn,
        "volunteers v",
        clauses,
        params,
        "v.code",
        lambda vid: _volunteer_view(conn, vid),
        id_column="v.id",
    )


def update_volunteer(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    phone: str | None = None,
    emergency_name: str | None = None,
    emergency_phone: str | None = None,
    emergency_relation: str | None = None,
    max_hours_per_week: int | None = None,
    min_rest_hours: int | None = None,
    notes: str | None = None,
) -> dict[str, Any]:
    """Update contact details and personal shift limits."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] in ("left", "rejected"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}; record is closed",
            code="volunteer_closed",
        )
    updates: dict[str, Any] = {}
    if phone is not None:
        updates["phone"] = clean_text(phone, "phone", max_length=40, allow_empty=True)
    if emergency_name is not None:
        updates["emergency_name"] = clean_text(
            emergency_name, "emergency_name", max_length=120, allow_empty=True
        )
    if emergency_phone is not None:
        updates["emergency_phone"] = clean_text(
            emergency_phone, "emergency_phone", max_length=40, allow_empty=True
        )
    if emergency_relation is not None:
        updates["emergency_relation"] = clean_text(
            emergency_relation, "emergency_relation", max_length=60, allow_empty=True
        )
    if max_hours_per_week is not None:
        updates["max_hours_per_week"] = bounded_int(
            max_hours_per_week, "max_hours_per_week", minimum=1, maximum=40
        )
    if min_rest_hours is not None:
        updates["min_rest_hours"] = bounded_int(
            min_rest_hours, "min_rest_hours", minimum=0, maximum=72
        )
    if notes is not None:
        updates["notes"] = clean_text(notes, "notes", max_length=1000, allow_empty=True)
    if not updates:
        raise ValidationError("nothing to update", code="empty_update")
    with mutate(conn):
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "emergency_name",
                    "emergency_phone",
                    "emergency_relation",
                    "max_hours_per_week",
                    "min_rest_hours",
                    "notes",
                    "phone",
                }
            ),
        )
        conn.execute(
            f"UPDATE volunteers SET {assignments} WHERE id = ?",
            [*updates.values(), int(volunteer["id"])],
        )
        audit.record(
            conn,
            actor,
            "volunteers.update",
            "volunteer",
            int(volunteer["id"]),
            {"code": volunteer["code"], "fields": sorted(updates)},
        )
    return _volunteer_view(conn, int(volunteer["id"]))


def _membership(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    value: str,
    *,
    table: str,
    column: str,
    allowed: tuple[str, ...],
    add: bool,
) -> dict[str, Any]:
    records.require_identifier(table, frozenset(t for t, _c in _MEMBERSHIP_TABLES), "table")
    records.require_identifier(
        column,
        frozenset(c for t, c in _MEMBERSHIP_TABLES if t == table),
        "column",
    )
    volunteer = get_volunteer(conn, code)
    chosen = _choice(value, allowed, column)
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        present = conn.execute(
            f"SELECT 1 FROM {table} WHERE volunteer_id = ? AND {column} = ?",
            (volunteer_id, chosen),
        ).fetchone()
        if add and present:
            raise ConflictError(
                f"{volunteer['code']} already has {column} {chosen}", code=f"{column}_exists"
            )
        if not add and not present:
            raise NotFoundError(
                f"{volunteer['code']} has no {column} {chosen}", code=f"{column}_not_found"
            )
        if add:
            conn.execute(
                f"INSERT INTO {table} (volunteer_id, {column}) VALUES (?, ?)",
                (volunteer_id, chosen),
            )
        else:
            if column == "role":
                future = conn.execute(
                    "SELECT COUNT(*) AS n FROM volunteer_signups s"
                    " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
                    " JOIN volunteer_opportunities o ON o.id = r.opportunity_id"
                    " WHERE s.volunteer_id = ? AND r.role = ?"
                    " AND s.status IN ('signed_up', 'waitlisted')"
                    " AND o.status IN ('open', 'closed')",
                    (volunteer_id, chosen),
                ).fetchone()
                if int(future["n"]):
                    raise ConflictError(
                        f"{volunteer['code']} holds future {chosen} sign-ups; cancel them first",
                        code="role_in_use",
                    )
            conn.execute(
                f"DELETE FROM {table} WHERE volunteer_id = ? AND {column} = ?",
                (volunteer_id, chosen),
            )
        audit.record(
            conn,
            actor,
            f"volunteers.{column}_{'add' if add else 'remove'}",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"], column: chosen},
        )
    return _volunteer_view(conn, volunteer_id)


def add_role(conn: sqlite3.Connection, actor: str, code: str, role: str) -> dict[str, Any]:
    """Give a volunteer a role they may sign up for."""
    return _membership(
        conn, actor, code, role, table="volunteer_roles", column="role", allowed=ROLES, add=True
    )


def remove_role(conn: sqlite3.Connection, actor: str, code: str, role: str) -> dict[str, Any]:
    """Remove a role; refused while future sign-ups use it."""
    return _membership(
        conn, actor, code, role, table="volunteer_roles", column="role", allowed=ROLES, add=False
    )


def add_skill(conn: sqlite3.Connection, actor: str, code: str, skill: str) -> dict[str, Any]:
    """Record a skill a volunteer brings."""
    return _membership(
        conn,
        actor,
        code,
        skill,
        table="volunteer_skills",
        column="skill",
        allowed=SKILLS,
        add=True,
    )


def remove_skill(conn: sqlite3.Connection, actor: str, code: str, skill: str) -> dict[str, Any]:
    """Remove a recorded skill."""
    return _membership(
        conn,
        actor,
        code,
        skill,
        table="volunteer_skills",
        column="skill",
        allowed=SKILLS,
        add=False,
    )


# ---------------------------------------------------------------- references


def _reference_view(conn: sqlite3.Connection, reference_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, v.code AS volunteer_code FROM volunteer_references r"
        " JOIN volunteers v ON v.id = r.volunteer_id WHERE r.id = ?",
        (reference_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"reference #{reference_id} does not exist", code="reference_not_found")
    return view


def add_reference(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    name: str,
    requested_on: str,
    contact: str = "",
    relation: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Request a reference for a volunteer."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] in ("left", "rejected"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}", code="volunteer_closed"
        )
    requested = parse_date(requested_on, "requested_on")
    referee = clean_text(name, "name", max_length=120)
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM volunteer_references WHERE volunteer_id = ?"
            " AND lower(name) = lower(?) AND status != 'declined'",
            (int(volunteer["id"]), referee),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"reference from {referee} is already on file", code="reference_exists"
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_references (volunteer_id, name, contact, relation,"
            " status, requested_on, notes) VALUES (?, ?, ?, ?, 'requested', ?, ?)",
            (
                int(volunteer["id"]),
                referee,
                clean_text(contact, "contact", max_length=120, allow_empty=True),
                clean_text(relation, "relation", max_length=60, allow_empty=True),
                requested.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        reference_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.reference_add",
            "volunteer",
            int(volunteer["id"]),
            {"code": volunteer["code"], "reference_id": reference_id, "name": referee},
        )
    return _reference_view(conn, reference_id)


def decide_reference(
    conn: sqlite3.Connection,
    actor: str,
    reference_id: int,
    *,
    outcome: str,
    on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Mark a requested reference received or declined."""
    chosen = _choice(outcome, ("received", "declined"), "outcome")
    decided = parse_date(on, "on")
    reference = _reference_view(conn, reference_id)
    if reference["status"] != "requested":
        raise StateError(
            f"reference #{reference_id} is already {reference['status']}", code="reference_decided"
        )
    if decided < parse_date(str(reference["requested_on"]), "requested_on"):
        raise ValidationError(
            "a reference cannot be decided before it was requested", code="bad_range"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_references SET status = ?, received_on = ?,"
            " notes = CASE WHEN ? <> '' THEN ? ELSE notes END WHERE id = ?",
            (
                chosen,
                decided.isoformat() if chosen == "received" else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
                reference_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "volunteers.reference_decide",
            "volunteer",
            int(reference["volunteer_id"]),
            {"reference_id": reference_id, "outcome": chosen},
        )
    return _reference_view(conn, reference_id)


def list_references(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """List a volunteer's references in request order."""
    volunteer = get_volunteer(conn, code)
    return _list(
        conn,
        "volunteer_references",
        ["volunteer_id = ?"],
        [int(volunteer["id"])],
        "requested_on, id",
        lambda rid: _reference_view(conn, rid),
    )


# ------------------------------------------------------- checks & onboarding


def record_check(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    status: str,
    on: str,
    reference: str = "",
    expires_on: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Record the state of a volunteer's background check.

    A clear check needs its reference, issue date and expiry; expiry
    may not precede issue. Recording a barred result on a live
    volunteer suspends them at once and cancels future sign-ups.
    """
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] in ("left", "rejected"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}", code="volunteer_closed"
        )
    check_kind = _choice(kind, CHECK_KINDS, "kind")
    check_status = _choice(status, CHECK_STATUSES, "status")
    issued = parse_date(on, "on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    number = clean_text(reference, "reference", max_length=60, allow_empty=True)
    if check_status == "clear":
        if not number:
            raise ValidationError(
                "a clear check needs its reference", code="check_reference_required"
            )
        if expires is None:
            raise ValidationError(
                "a clear check needs an expiry date", code="check_expiry_required"
            )
        if expires < issued:
            raise ValidationError("check expiry cannot precede its issue", code="bad_range")
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        conn.execute(
            "UPDATE volunteers SET check_kind = ?, check_status = ?,"
            " check_reference = ?, check_issued_on = ?, check_expires_on = ?"
            " WHERE id = ?",
            (
                check_kind,
                check_status,
                number,
                issued.isoformat(),
                expires.isoformat() if expires else None,
                volunteer_id,
            ),
        )
        cancelled = 0
        if check_status == "barred" and volunteer["status"] in ("checked", "trained", "active"):
            cancelled = _cancel_future_signups(conn, volunteer_id, issued, "check barred")
            conn.execute(
                "UPDATE volunteers SET status = 'suspended', suspended_from = ?,"
                " status_on = ?, status_note = ? WHERE id = ?",
                (
                    str(volunteer["status"]),
                    issued.isoformat(),
                    clean_text(note or "background check barred", "note", max_length=500),
                    volunteer_id,
                ),
            )
        audit.record(
            conn,
            actor,
            "volunteers.check_record",
            "volunteer",
            volunteer_id,
            {
                "code": volunteer["code"],
                "kind": check_kind,
                "status": check_status,
                "cancelled_signups": cancelled,
            },
        )
    return _volunteer_view(conn, volunteer_id)


def _check_current(volunteer: dict[str, Any], day: date) -> bool:
    return (
        volunteer["check_status"] == "clear"
        and volunteer["check_issued_on"] is not None
        and parse_date(str(volunteer["check_issued_on"]), "check_issued_on") <= day
        and volunteer["check_expires_on"] is not None
        and day <= parse_date(str(volunteer["check_expires_on"]), "check_expires_on")
    )


def _training_current(conn: sqlite3.Connection, volunteer_id: int, kind: str, day: date) -> bool:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM volunteer_training_completions c"
        " JOIN volunteer_training_courses t ON t.id = c.course_id"
        " WHERE c.volunteer_id = ? AND t.kind = ? AND c.outcome = 'passed'"
        " AND c.completed_on <= ? AND (c.expires_on IS NULL OR c.expires_on >= ?)",
        (volunteer_id, kind, day.isoformat(), day.isoformat()),
    ).fetchone()
    return int(row["n"]) > 0


def _set_status(
    conn: sqlite3.Connection,
    volunteer_id: int,
    status: str,
    on: date,
    note: str,
    *,
    suspended_from: str | None = None,
) -> None:
    conn.execute(
        "UPDATE volunteers SET status = ?, status_on = ?, status_note = ?,"
        " suspended_from = ? WHERE id = ?",
        (status, on.isoformat(), note, suspended_from, volunteer_id),
    )


def _transition_day(volunteer: dict[str, Any], on: str) -> date:
    day = parse_date(on, "on")
    if day < parse_date(str(volunteer["applied_on"]), "applied_on"):
        raise ValidationError("a transition cannot precede the application", code="bad_range")
    if day < parse_date(str(volunteer["status_on"]), "status_on"):
        raise ValidationError(
            "transitions may not be backdated past the last one", code="bad_range"
        )
    return day


def interview_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, interviewer: str
) -> dict[str, Any]:
    """Record a passed interview: applied -> interviewed."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "applied":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not applied",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    who = clean_text(interviewer, "interviewer", max_length=120)
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        conn.execute(
            "UPDATE volunteers SET interview_on = ?, interviewer = ? WHERE id = ?",
            (day.isoformat(), who, volunteer_id),
        )
        _set_status(conn, volunteer_id, "interviewed", day, f"interviewed by {who}")
        audit.record(
            conn,
            actor,
            "volunteers.interview",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"], "interviewer": who},
        )
    return _volunteer_view(conn, volunteer_id)


def mark_checked(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """interviewed -> checked: clear check in date, two references in."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "interviewed":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not interviewed",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    if not _check_current(volunteer, day):
        raise StateError(
            f"volunteer {volunteer['code']} has no clear check in date on {day}",
            code="check_not_current",
        )
    if int(volunteer["references_received"]) < REQUIRED_REFERENCES:
        raise StateError(
            f"volunteer {volunteer['code']} has {volunteer['references_received']}"
            f" of {REQUIRED_REFERENCES} references received",
            code="references_outstanding",
        )
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        _set_status(conn, volunteer_id, "checked", day, "check clear, references received")
        audit.record(
            conn,
            actor,
            "volunteers.checked",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"]},
        )
    return _volunteer_view(conn, volunteer_id)


def mark_trained(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """checked -> trained: core training current on the day."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "checked":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not checked",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    volunteer_id = int(volunteer["id"])
    missing = [
        kind for kind in CORE_TRAINING_KINDS if not _training_current(conn, volunteer_id, kind, day)
    ]
    if missing:
        raise StateError(
            f"volunteer {volunteer['code']} lacks current training: {', '.join(missing)}",
            code="training_outstanding",
        )
    with mutate(conn):
        _set_status(conn, volunteer_id, "trained", day, "core training current")
        audit.record(
            conn,
            actor,
            "volunteers.trained",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"]},
        )
    return _volunteer_view(conn, volunteer_id)


def activate_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """trained -> active: emergency contact and a role are required."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "trained":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not trained",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    if not volunteer["emergency_name"] or not volunteer["emergency_phone"]:
        raise StateError(
            f"volunteer {volunteer['code']} has no emergency contact on file",
            code="emergency_contact_missing",
        )
    if not volunteer["roles"]:
        raise StateError(f"volunteer {volunteer['code']} holds no role", code="role_missing")
    if not _check_current(volunteer, day):
        raise StateError(
            f"volunteer {volunteer['code']} check is not in date on {day}",
            code="check_not_current",
        )
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        _set_status(conn, volunteer_id, "active", day, "onboarding complete")
        audit.record(
            conn,
            actor,
            "volunteers.activate",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"]},
        )
    return _volunteer_view(conn, volunteer_id)


def suspend_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Suspend a checked/trained/active volunteer; future shifts go."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] not in ("checked", "trained", "active"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']} and cannot be suspended",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    reason = clean_text(note, "note", max_length=500)
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        cancelled = _cancel_future_signups(conn, volunteer_id, day, "volunteer suspended")
        _set_status(
            conn,
            volunteer_id,
            "suspended",
            day,
            reason,
            suspended_from=str(volunteer["status"]),
        )
        audit.record(
            conn,
            actor,
            "volunteers.suspend",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"], "cancelled_signups": cancelled},
        )
    return _volunteer_view(conn, volunteer_id)


def reinstate_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Return a suspended volunteer to where they were suspended from."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "suspended":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not suspended",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    if volunteer["check_status"] == "barred":
        raise StateError(
            f"volunteer {volunteer['code']} is barred by their background check",
            code="check_barred",
        )
    target = str(volunteer["suspended_from"] or "checked")
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        _set_status(
            conn,
            volunteer_id,
            target,
            day,
            clean_text(note or "reinstated", "note", max_length=500),
        )
        audit.record(
            conn,
            actor,
            "volunteers.reinstate",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"], "status": target},
        )
    return _volunteer_view(conn, volunteer_id)


def leave_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Mark a volunteer as left; future sign-ups are cancelled."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] in ("left", "rejected"):
        raise StateError(
            f"volunteer {volunteer['code']} is already {volunteer['status']}",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        cancelled = _cancel_future_signups(conn, volunteer_id, day, "volunteer left")
        _set_status(
            conn,
            volunteer_id,
            "left",
            day,
            clean_text(note or "left the programme", "note", max_length=500),
        )
        audit.record(
            conn,
            actor,
            "volunteers.leave",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"], "cancelled_signups": cancelled},
        )
    return _volunteer_view(conn, volunteer_id)


def rejoin_volunteer(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """A leaver rejoins at applied; history, hours and badges stay."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] != "left":
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}, not left",
            code="bad_transition",
        )
    day = parse_date(on, "on")
    if day < parse_date(str(volunteer["status_on"]), "status_on"):
        raise ValidationError("rejoining cannot precede leaving", code="bad_range")
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        # One statement: status_on must never precede the new applied_on.
        conn.execute(
            "UPDATE volunteers SET applied_on = ?, interview_on = NULL,"
            " interviewer = '', status = 'applied', status_on = ?,"
            " status_note = 'rejoined the programme', suspended_from = NULL"
            " WHERE id = ?",
            (day.isoformat(), day.isoformat(), volunteer_id),
        )
        audit.record(
            conn,
            actor,
            "volunteers.rejoin",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"]},
        )
    return _volunteer_view(conn, volunteer_id)


def reject_volunteer(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Reject an applicant still in the early pipeline."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] not in ("applied", "interviewed"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']} and cannot be rejected",
            code="bad_transition",
        )
    day = _transition_day(volunteer, on)
    volunteer_id = int(volunteer["id"])
    with mutate(conn):
        _set_status(
            conn,
            volunteer_id,
            "rejected",
            day,
            clean_text(note, "note", max_length=500),
        )
        audit.record(
            conn,
            actor,
            "volunteers.reject",
            "volunteer",
            volunteer_id,
            {"code": volunteer["code"]},
        )
    return _volunteer_view(conn, volunteer_id)


# ------------------------------------------------------------------ training


def _course_view(conn: sqlite3.Connection, course_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM volunteer_training_courses WHERE id = ?", (course_id,)
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"course #{course_id} does not exist", code="course_not_found")
    stats = conn.execute(
        "SELECT COUNT(*) AS completions,"
        " COALESCE(SUM(outcome = 'passed'), 0) AS passed"
        " FROM volunteer_training_completions WHERE course_id = ?",
        (course_id,),
    ).fetchone()
    view["completions"] = int(stats["completions"])
    view["passed"] = int(stats["passed"])
    return view


def get_course(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one training course by code."""
    row = conn.execute(
        "SELECT id FROM volunteer_training_courses WHERE code = ?",
        (clean_code(code, "course code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"course {code} does not exist", code="course_not_found")
    return _course_view(conn, int(row["id"]))


def create_course(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    kind: str,
    provider: str = "",
    validity_months: int = 12,
    duration_minutes: int = 60,
    notes: str = "",
) -> dict[str, Any]:
    """Create a training course; validity 0 never expires."""
    course_code = clean_code(code, "course code")
    course_kind = _choice(kind, TRAINING_KINDS, "kind")
    validity = bounded_int(validity_months, "validity_months", minimum=0, maximum=120)
    duration = bounded_int(duration_minutes, "duration_minutes", minimum=1, maximum=10080)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM volunteer_training_courses WHERE code = ?", (course_code,)
        ).fetchone():
            raise ConflictError(f"course {course_code} already exists", code="course_exists")
        cursor = conn.execute(
            "INSERT INTO volunteer_training_courses (code, title, kind, provider,"
            " validity_months, duration_minutes, status, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, 'active', ?)",
            (
                course_code,
                clean_text(title, "title", max_length=160),
                course_kind,
                clean_text(provider, "provider", max_length=120, allow_empty=True),
                validity,
                duration,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        course_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.course_create",
            "volunteer_training_course",
            course_id,
            {"code": course_code, "kind": course_kind},
        )
    return _course_view(conn, course_id)


def list_courses(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List training courses, optionally by kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, TRAINING_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, COURSE_STATUSES, "status"))
    return _list(
        conn,
        "volunteer_training_courses",
        clauses,
        params,
        "kind, code",
        lambda cid: _course_view(conn, cid),
    )


def retire_course(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a course; existing completions keep their expiry."""
    course = get_course(conn, code)
    if course["status"] == "retired":
        raise StateError(f"course {course['code']} is already retired", code="course_retired")
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_training_courses SET status = 'retired' WHERE id = ?",
            (int(course["id"]),),
        )
        audit.record(
            conn,
            actor,
            "volunteers.course_retire",
            "volunteer_training_course",
            int(course["id"]),
            {"code": course["code"]},
        )
    return _course_view(conn, int(course["id"]))


def _completion_view(conn: sqlite3.Connection, completion_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, v.code AS volunteer_code, t.code AS course_code,"
        " t.kind AS course_kind, t.title AS course_title"
        " FROM volunteer_training_completions c"
        " JOIN volunteers v ON v.id = c.volunteer_id"
        " JOIN volunteer_training_courses t ON t.id = c.course_id"
        " WHERE c.id = ?",
        (completion_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"completion #{completion_id} does not exist", code="completion_not_found"
        )
    return view


def record_training(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    course_code: str,
    *,
    completed_on: str,
    outcome: str = "passed",
    assessor: str = "",
    score_percent: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a course completion; expiry derives from validity."""
    volunteer = get_volunteer(conn, code)
    if volunteer["status"] in ("left", "rejected"):
        raise StateError(
            f"volunteer {volunteer['code']} is {volunteer['status']}", code="volunteer_closed"
        )
    course = get_course(conn, course_code)
    if course["status"] == "retired":
        raise StateError(f"course {course['code']} is retired", code="course_retired")
    result = _choice(outcome, COMPLETION_OUTCOMES, "outcome")
    completed = parse_date(completed_on, "completed_on")
    if completed < parse_date(str(volunteer["applied_on"]), "applied_on"):
        raise ValidationError("training cannot precede the application", code="bad_range")
    score = (
        bounded_int(score_percent, "score_percent", minimum=0, maximum=100)
        if score_percent is not None
        else None
    )
    validity = int(course["validity_months"])
    expires = _add_months(completed, validity) - timedelta(days=1) if validity else None
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM volunteer_training_completions WHERE volunteer_id = ?"
            " AND course_id = ? AND completed_on = ?",
            (int(volunteer["id"]), int(course["id"]), completed.isoformat()),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"{volunteer['code']} already has a {course['code']} completion" f" on {completed}",
                code="completion_exists",
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_training_completions (volunteer_id, course_id,"
            " completed_on, expires_on, outcome, assessor, score_percent, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(volunteer["id"]),
                int(course["id"]),
                completed.isoformat(),
                expires.isoformat() if expires else None,
                result,
                clean_text(assessor, "assessor", max_length=120, allow_empty=True),
                score,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        completion_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.training_record",
            "volunteer",
            int(volunteer["id"]),
            {"code": volunteer["code"], "course": course["code"], "outcome": result},
        )
    return _completion_view(conn, completion_id)


def list_training(
    conn: sqlite3.Connection, code: str, *, kind: str | None = None
) -> list[dict[str, Any]]:
    """List a volunteer's completions, newest first."""
    volunteer = get_volunteer(conn, code)
    clauses = ["c.volunteer_id = ?"]
    params: list[Any] = [int(volunteer["id"])]
    if kind is not None:
        clauses.append("t.kind = ?")
        params.append(_choice(kind, TRAINING_KINDS, "kind"))
    return _list(
        conn,
        "volunteer_training_completions c"
        " JOIN volunteer_training_courses t ON t.id = c.course_id",
        clauses,
        params,
        "c.completed_on DESC, c.id DESC",
        lambda cid: _completion_view(conn, cid),
        id_column="c.id",
    )


# --------------------------------------------------------------- opportunities


def _role_view(conn: sqlite3.Connection, role_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, o.code AS opportunity_code FROM volunteer_opportunity_roles r"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id WHERE r.id = ?",
        (role_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"opportunity role #{role_id} does not exist", code="role_not_found")
    counts = conn.execute(
        "SELECT status, COUNT(*) AS n FROM volunteer_signups"
        " WHERE opportunity_role_id = ? GROUP BY status",
        (role_id,),
    ).fetchall()
    by_status = {str(r["status"]): int(r["n"]) for r in counts}
    view["signed_up"] = by_status.get("signed_up", 0)
    view["waitlisted"] = by_status.get("waitlisted", 0)
    view["places_left"] = max(int(view["capacity"]) - view["signed_up"], 0)
    return view


def _opportunity_view(conn: sqlite3.Connection, opportunity_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, v.code AS venue_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM volunteer_opportunities o"
        " LEFT JOIN venues v ON v.id = o.venue_id"
        " LEFT JOIN performances pf ON pf.id = o.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE o.id = ?",
        (opportunity_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"opportunity #{opportunity_id} does not exist", code="opportunity_not_found"
        )
    roles = conn.execute(
        "SELECT id FROM volunteer_opportunity_roles WHERE opportunity_id = ? ORDER BY role",
        (opportunity_id,),
    ).fetchall()
    view["roles"] = [_role_view(conn, int(r["id"])) for r in roles]
    view["capacity"] = sum(int(r["capacity"]) for r in view["roles"])
    view["signed_up"] = sum(int(r["signed_up"]) for r in view["roles"])
    view["waitlisted"] = sum(int(r["waitlisted"]) for r in view["roles"])
    view["places_left"] = sum(int(r["places_left"]) for r in view["roles"])
    start = parse_datetime(str(view["starts_at"]), "starts_at")
    end = parse_datetime(str(view["ends_at"]), "ends_at")
    view["shift_minutes"] = _minutes(start, end)
    return view


def get_opportunity(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one opportunity by code, with its roles and fill."""
    row = conn.execute(
        "SELECT id FROM volunteer_opportunities WHERE code = ?",
        (clean_code(code, "opportunity code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"opportunity {code} does not exist", code="opportunity_not_found")
    return _opportunity_view(conn, int(row["id"]))


def create_opportunity(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    starts_at: str,
    ends_at: str,
    kind: str = "performance",
    venue_code: str | None = None,
    performance_id: int | None = None,
    signup_deadline_at: str | None = None,
    travel_cap_cents: int = 1_500,
    meal_cap_cents: int = 1_000,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a shift opportunity, linked to a performance or standalone."""
    opportunity_code = clean_code(code, "opportunity code")
    opportunity_kind = _choice(kind, OPPORTUNITY_KINDS, "kind")
    start = parse_datetime(starts_at, "starts_at")
    end = parse_datetime(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("a shift must end after it starts", code="bad_range")
    if _minutes(start, end) > MAX_SHIFT_MINUTES:
        raise ValidationError("a volunteer shift may not exceed sixteen hours", code="bad_range")
    deadline = (
        parse_datetime(signup_deadline_at, "signup_deadline_at")
        if signup_deadline_at
        else start - timedelta(hours=2)
    )
    if deadline > start:
        raise ValidationError("the sign-up deadline cannot fall after the shift", code="bad_range")
    travel_cap = bounded_int(travel_cap_cents, "travel_cap_cents", minimum=0, maximum=MAX_CAP_CENTS)
    meal_cap = bounded_int(meal_cap_cents, "meal_cap_cents", minimum=0, maximum=MAX_CAP_CENTS)
    venue = venues.get_venue(conn, venue_code) if venue_code is not None else None
    if opportunity_kind == "performance" and performance_id is None:
        raise ValidationError(
            "a performance opportunity needs a performance", code="performance_required"
        )
    performance: dict[str, Any] | None = None
    if performance_id is not None:
        row = conn.execute(
            "SELECT pf.*, st.venue_id FROM performances pf"
            " JOIN stages st ON st.id = pf.stage_id WHERE pf.id = ?",
            (performance_id,),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"performance #{performance_id} does not exist", code="performance_not_found"
            )
        performance = dict(row)
        if performance["status"] in ("cancelled", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_unavailable",
            )
        curtain = parse_datetime(str(performance["starts_at"]), "starts_at")
        if not (curtain - timedelta(hours=6) <= start <= curtain + timedelta(hours=6)):
            raise ValidationError(
                "a performance shift must start within six hours of curtain",
                code="shift_far_from_performance",
            )
        if venue is not None and int(venue["id"]) != int(performance["venue_id"]):
            raise ValidationError(
                "the venue does not match the performance's venue", code="venue_mismatch"
            )
    venue_id = (
        int(venue["id"]) if venue else (int(performance["venue_id"]) if performance else None)
    )
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM volunteer_opportunities WHERE code = ?", (opportunity_code,)
        ).fetchone():
            raise ConflictError(
                f"opportunity {opportunity_code} already exists", code="opportunity_exists"
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_opportunities (code, title, kind, venue_id,"
            " performance_id, starts_at, ends_at, signup_deadline_at, status,"
            " travel_cap_cents, meal_cap_cents, status_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?, ?, ?, ?)",
            (
                opportunity_code,
                clean_text(title, "title", max_length=160),
                opportunity_kind,
                venue_id,
                performance_id,
                format_datetime(start),
                format_datetime(end),
                format_datetime(deadline),
                travel_cap,
                meal_cap,
                start.date().isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        opportunity_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.opportunity_create",
            "volunteer_opportunity",
            opportunity_id,
            {"code": opportunity_code, "kind": opportunity_kind, "performance_id": performance_id},
        )
    return _opportunity_view(conn, opportunity_id)


def list_opportunities(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    venue_code: str | None = None,
    performance_id: int | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List opportunities in start order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("o.status = ?")
        params.append(_choice(status, OPPORTUNITY_STATUSES, "status"))
    if kind is not None:
        clauses.append("o.kind = ?")
        params.append(_choice(kind, OPPORTUNITY_KINDS, "kind"))
    if venue_code is not None:
        clauses.append("o.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    if performance_id is not None:
        clauses.append("o.performance_id = ?")
        params.append(performance_id)
    return _list(
        conn,
        "volunteer_opportunities o",
        clauses,
        params,
        "o.starts_at, o.code",
        lambda oid: _opportunity_view(conn, oid),
        id_column="o.id",
    )


def add_opportunity_role(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    role: str,
    capacity: int = 1,
    requires_check: bool = True,
    required_training_kind: str | None = None,
    required_skill: str | None = None,
    min_age: int = 16,
) -> dict[str, Any]:
    """Add a role with capacity and gates to a draft/open opportunity."""
    opportunity = get_opportunity(conn, code)
    if opportunity["status"] not in ("draft", "open"):
        raise StateError(
            f"opportunity {opportunity['code']} is {opportunity['status']}",
            code="opportunity_closed",
        )
    chosen_role = _choice(role, ROLES, "role")
    places = bounded_int(capacity, "capacity", minimum=1, maximum=500)
    training = (
        _choice(required_training_kind, TRAINING_KINDS, "required_training_kind")
        if required_training_kind
        else None
    )
    skill = _choice(required_skill, SKILLS, "required_skill") if required_skill else None
    age = bounded_int(min_age, "min_age", minimum=14, maximum=99)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM volunteer_opportunity_roles" " WHERE opportunity_id = ? AND role = ?",
            (int(opportunity["id"]), chosen_role),
        ).fetchone():
            raise ConflictError(
                f"opportunity {opportunity['code']} already has a {chosen_role} role",
                code="opportunity_role_exists",
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_opportunity_roles (opportunity_id, role, capacity,"
            " requires_check, required_training_kind, required_skill, min_age)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(opportunity["id"]),
                chosen_role,
                places,
                1 if requires_check else 0,
                training,
                skill,
                age,
            ),
        )
        role_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.opportunity_role_add",
            "volunteer_opportunity",
            int(opportunity["id"]),
            {"code": opportunity["code"], "role": chosen_role, "capacity": places},
        )
    return _role_view(conn, role_id)


def set_role_capacity(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    role: str,
    *,
    capacity: int,
    on: str,
) -> dict[str, Any]:
    """Resize a role; never below confirmed sign-ups, promotes waitlist."""
    opportunity = get_opportunity(conn, code)
    if opportunity["status"] not in ("draft", "open"):
        raise StateError(
            f"opportunity {opportunity['code']} is {opportunity['status']}",
            code="opportunity_closed",
        )
    chosen_role = _choice(role, ROLES, "role")
    places = bounded_int(capacity, "capacity", minimum=1, maximum=500)
    day = parse_date(on, "on")
    row = conn.execute(
        "SELECT id FROM volunteer_opportunity_roles WHERE opportunity_id = ? AND role = ?",
        (int(opportunity["id"]), chosen_role),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"opportunity {opportunity['code']} has no {chosen_role} role",
            code="opportunity_role_not_found",
        )
    role_id = int(row["id"])
    current = _role_view(conn, role_id)
    if places < int(current["signed_up"]):
        raise ConflictError(
            f"capacity {places} is below {current['signed_up']} confirmed sign-ups",
            code="capacity_below_signups",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_opportunity_roles SET capacity = ? WHERE id = ?",
            (places, role_id),
        )
        promoted = _promote_waitlist(conn, role_id, day)
        audit.record(
            conn,
            actor,
            "volunteers.opportunity_role_capacity",
            "volunteer_opportunity",
            int(opportunity["id"]),
            {
                "code": opportunity["code"],
                "role": chosen_role,
                "capacity": places,
                "promoted": promoted,
            },
        )
    return _role_view(conn, role_id)


def _opportunity_transition(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    target: str,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    opportunity = get_opportunity(conn, code)
    day = parse_date(on, "on")
    status = str(opportunity["status"])
    start = parse_datetime(str(opportunity["starts_at"]), "starts_at")
    end = parse_datetime(str(opportunity["ends_at"]), "ends_at")
    allowed = {
        "open": ("draft",),
        "closed": ("open",),
        "completed": ("open", "closed"),
        "cancelled": ("draft", "open", "closed"),
    }[target]
    if status not in allowed:
        raise StateError(
            f"opportunity {opportunity['code']} is {status}, cannot become {target}",
            code="bad_transition",
        )
    if target == "open" and not opportunity["roles"]:
        raise StateError(
            f"opportunity {opportunity['code']} has no roles to open",
            code="opportunity_role_missing",
        )
    if target == "completed":
        if day < end.date():
            raise StateError(
                f"opportunity {opportunity['code']} has not ended yet",
                code="opportunity_not_ended",
            )
        pending = conn.execute(
            "SELECT COUNT(*) AS n FROM volunteer_signups s"
            " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
            " WHERE r.opportunity_id = ? AND s.status = 'signed_up'"
            " AND s.attendance = 'pending'",
            (int(opportunity["id"]),),
        ).fetchone()
        if int(pending["n"]):
            raise StateError(
                f"{pending['n']} confirmed sign-ups still lack attendance",
                code="attendance_outstanding",
            )
    if target in ("closed", "cancelled") and not note:
        raise ValidationError(f"a note is required to mark {target}", code="note_required")
    opportunity_id = int(opportunity["id"])
    with mutate(conn):
        cancelled = 0
        if target == "cancelled":
            cursor = conn.execute(
                "UPDATE volunteer_signups SET status = 'cancelled', cancelled_on = ?,"
                " cancel_reason = 'opportunity cancelled' WHERE status IN"
                " ('signed_up', 'waitlisted') AND opportunity_role_id IN"
                " (SELECT id FROM volunteer_opportunity_roles WHERE opportunity_id = ?)",
                (day.isoformat(), opportunity_id),
            )
            cancelled = int(cursor.rowcount)
        conn.execute(
            "UPDATE volunteer_opportunities SET status = ?, status_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                target,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                opportunity_id,
            ),
        )
        audit.record(
            conn,
            actor,
            f"volunteers.opportunity_{target}",
            "volunteer_opportunity",
            opportunity_id,
            {
                "code": opportunity["code"],
                "cancelled_signups": cancelled,
                "starts_at": format_datetime(start),
            },
        )
    return _opportunity_view(conn, opportunity_id)


def open_opportunity(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Open a drafted opportunity for sign-ups (needs a role)."""
    return _opportunity_transition(conn, actor, code, target="open", on=on)


def close_opportunity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Close sign-ups early; confirmed volunteers stay confirmed."""
    return _opportunity_transition(conn, actor, code, target="closed", on=on, note=note)


def cancel_opportunity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Cancel an opportunity and every live sign-up, strike-free."""
    return _opportunity_transition(conn, actor, code, target="cancelled", on=on, note=note)


def complete_opportunity(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str
) -> dict[str, Any]:
    """Complete an opportunity once attendance is fully recorded."""
    return _opportunity_transition(conn, actor, code, target="completed", on=on)


# ------------------------------------------------------------------- sign-ups


def _signup_view(conn: sqlite3.Connection, signup_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS volunteer_code, v.full_name AS volunteer_name,"
        " r.role, o.code AS opportunity_code, o.title AS opportunity_title,"
        " o.starts_at, o.ends_at, o.performance_id"
        " FROM volunteer_signups s JOIN volunteers v ON v.id = s.volunteer_id"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id WHERE s.id = ?",
        (signup_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sign-up #{signup_id} does not exist", code="signup_not_found")
    return view


def _confirmed_shifts(
    conn: sqlite3.Connection, volunteer_id: int, *, exclude_role_id: int | None = None
) -> list[tuple[datetime, datetime, str]]:
    rows = conn.execute(
        "SELECT o.code, o.starts_at, o.ends_at FROM volunteer_signups s"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id"
        " WHERE s.volunteer_id = ? AND s.status = 'signed_up'"
        " AND o.status != 'cancelled' AND s.opportunity_role_id != ?"
        " ORDER BY o.starts_at",
        (volunteer_id, exclude_role_id if exclude_role_id is not None else -1),
    ).fetchall()
    return [
        (
            parse_datetime(str(r["starts_at"]), "starts_at"),
            parse_datetime(str(r["ends_at"]), "ends_at"),
            str(r["code"]),
        )
        for r in rows
    ]


def _eligibility_reasons(
    conn: sqlite3.Connection,
    volunteer: dict[str, Any],
    opportunity: dict[str, Any],
    role_row: dict[str, Any],
    *,
    on: date,
    for_promotion: bool = False,
) -> list[tuple[str, str]]:
    """Every gate a sign-up must pass, as (code, message) pairs."""
    reasons: list[tuple[str, str]] = []
    start = parse_datetime(str(opportunity["starts_at"]), "starts_at")
    end = parse_datetime(str(opportunity["ends_at"]), "ends_at")
    shift_day = start.date()
    if not for_promotion:
        if opportunity["status"] != "open":
            reasons.append(
                ("opportunity_not_open", f"opportunity is {opportunity['status']}, not open")
            )
        deadline = parse_datetime(str(opportunity["signup_deadline_at"]), "signup_deadline_at")
        if datetime(on.year, on.month, on.day, 23, 59) > deadline and on > deadline.date():
            reasons.append(("signup_deadline_passed", "the sign-up deadline has passed"))
        if on > shift_day:
            reasons.append(("shift_in_past", "the shift has already started"))
    held = conn.execute(
        "SELECT COUNT(*) AS n FROM volunteer_signups s"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " WHERE s.volunteer_id = ? AND r.opportunity_id = ?"
        " AND s.status IN ('signed_up', 'waitlisted')"
        " AND NOT (s.opportunity_role_id = ? AND s.status = 'waitlisted')",
        (int(volunteer["id"]), int(opportunity["id"]), int(role_row["id"])),
    ).fetchone()
    if int(held["n"]):
        reasons.append(("signup_exists", "volunteer already holds a place on this opportunity"))
    if volunteer["status"] != "active":
        reasons.append(("volunteer_not_active", f"volunteer is {volunteer['status']}, not active"))
    if role_row["role"] not in volunteer["roles"]:
        reasons.append(("role_not_held", f"volunteer does not hold role {role_row['role']}"))
    if role_row["required_skill"] and role_row["required_skill"] not in volunteer["skills"]:
        reasons.append(("skill_missing", f"role needs skill {role_row['required_skill']}"))
    if volunteer["date_of_birth"]:
        age = _age_on(parse_date(str(volunteer["date_of_birth"]), "date_of_birth"), shift_day)
        if age < int(role_row["min_age"]):
            reasons.append(
                (
                    "under_age",
                    f"volunteer is {age} on the shift date," f" role needs {role_row['min_age']}",
                )
            )
    elif int(role_row["min_age"]) > 16:
        reasons.append(("age_unknown", "role has an age gate but no date of birth is on file"))
    if int(role_row["requires_check"]) and not _check_current(volunteer, shift_day):
        reasons.append(("check_not_current", "no clear background check in date on the shift date"))
    training = role_row["required_training_kind"]
    if training and not _training_current(conn, int(volunteer["id"]), str(training), shift_day):
        reasons.append(
            ("training_not_current", f"{training} training is not current on the shift date")
        )
    shifts = _confirmed_shifts(conn, int(volunteer["id"]), exclude_role_id=int(role_row["id"]))
    for other_start, other_end, other_code in shifts:
        if start < other_end and other_start < end:
            reasons.append(("shift_overlap", f"overlaps confirmed shift {other_code}"))
            break
    rest = timedelta(hours=int(volunteer["min_rest_hours"]))
    if rest:
        for other_start, other_end, other_code in shifts:
            if other_end <= start and start - other_end < rest:
                reasons.append(
                    (
                        "rest_breach",
                        f"less than {volunteer['min_rest_hours']}h rest" f" after {other_code}",
                    )
                )
                break
            if end <= other_start and other_start - end < rest:
                reasons.append(
                    (
                        "rest_breach",
                        f"less than {volunteer['min_rest_hours']}h rest" f" before {other_code}",
                    )
                )
                break
    week_start = shift_day - timedelta(days=shift_day.weekday())
    week_end = week_start + timedelta(days=7)
    week_minutes = _minutes(start, end) + sum(
        _minutes(s, e) for s, e, _c in shifts if week_start <= s.date() < week_end
    )
    if week_minutes > int(volunteer["max_hours_per_week"]) * 60:
        reasons.append(
            (
                "weekly_cap_exceeded",
                f"{week_minutes} minutes that ISO week exceeds the"
                f" {volunteer['max_hours_per_week']}h cap",
            )
        )
    return reasons


def check_eligibility(
    conn: sqlite3.Connection, code: str, opportunity_code: str, role: str, *, on: str
) -> dict[str, Any]:
    """Answer whether a volunteer may take a role, with every reason."""
    volunteer = get_volunteer(conn, code)
    opportunity = get_opportunity(conn, opportunity_code)
    chosen_role = _choice(role, ROLES, "role")
    role_row = next((r for r in opportunity["roles"] if r["role"] == chosen_role), None)
    if role_row is None:
        raise NotFoundError(
            f"opportunity {opportunity['code']} has no {chosen_role} role",
            code="opportunity_role_not_found",
        )
    day = parse_date(on, "on")
    reasons = _eligibility_reasons(conn, volunteer, opportunity, role_row, on=day)
    return {
        "volunteer_code": volunteer["code"],
        "opportunity_code": opportunity["code"],
        "role": chosen_role,
        "on": day.isoformat(),
        "eligible": not reasons,
        "places_left": int(role_row["places_left"]),
        "reasons": [{"code": c, "message": m} for c, m in reasons],
    }


def sign_up(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    opportunity_code: str,
    role: str,
    *,
    on: str,
    waitlist: bool = False,
) -> dict[str, Any]:
    """Sign an eligible volunteer up, or waitlist them if full."""
    volunteer = get_volunteer(conn, code)
    opportunity = get_opportunity(conn, opportunity_code)
    chosen_role = _choice(role, ROLES, "role")
    role_row = next((r for r in opportunity["roles"] if r["role"] == chosen_role), None)
    if role_row is None:
        raise NotFoundError(
            f"opportunity {opportunity['code']} has no {chosen_role} role",
            code="opportunity_role_not_found",
        )
    day = parse_date(on, "on")
    reasons = _eligibility_reasons(conn, volunteer, opportunity, role_row, on=day)
    if reasons:
        first_code, first_message = reasons[0]
        if first_code == "signup_exists":
            raise ConflictError(first_message, code=first_code)
        raise StateError(first_message, code=first_code)
    full = int(role_row["places_left"]) <= 0
    if full and not waitlist:
        raise ConflictError(
            f"the {chosen_role} role on {opportunity['code']} is full",
            code="role_full",
        )
    status = "waitlisted" if full else "signed_up"
    with mutate(conn):
        duplicate = conn.execute(
            "SELECT id FROM volunteer_signups WHERE volunteer_id = ?"
            " AND opportunity_role_id IN (SELECT id FROM volunteer_opportunity_roles"
            " WHERE opportunity_id = ?) AND status IN ('signed_up', 'waitlisted')",
            (int(volunteer["id"]), int(opportunity["id"])),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"{volunteer['code']} already holds a place on {opportunity['code']}",
                code="signup_exists",
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_signups (volunteer_id, opportunity_role_id,"
            " status, signed_up_on) VALUES (?, ?, ?, ?)",
            (int(volunteer["id"]), int(role_row["id"]), status, day.isoformat()),
        )
        signup_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.signup",
            "volunteer_signup",
            signup_id,
            {
                "volunteer": volunteer["code"],
                "opportunity": opportunity["code"],
                "role": chosen_role,
                "status": status,
            },
        )
    return _signup_view(conn, signup_id)


def _promote_waitlist(conn: sqlite3.Connection, role_id: int, on: date) -> int:
    """Promote earliest still-eligible waitlisted volunteers; call in mutate."""
    role_row = _role_view(conn, role_id)
    opportunity = _opportunity_view(conn, int(role_row["opportunity_id"]))
    if opportunity["status"] not in ("open", "closed"):
        return 0
    promoted = 0
    while int(_role_view(conn, role_id)["places_left"]) > 0:
        waiting = conn.execute(
            "SELECT id, volunteer_id FROM volunteer_signups"
            " WHERE opportunity_role_id = ? AND status = 'waitlisted' ORDER BY id",
            (role_id,),
        ).fetchall()
        advanced = False
        for candidate in waiting:
            volunteer = _volunteer_view(conn, int(candidate["volunteer_id"]))
            fresh_role = _role_view(conn, role_id)
            if _eligibility_reasons(
                conn, volunteer, opportunity, fresh_role, on=on, for_promotion=True
            ):
                continue
            conn.execute(
                "UPDATE volunteer_signups SET status = 'signed_up' WHERE id = ?",
                (int(candidate["id"]),),
            )
            promoted += 1
            advanced = True
            break
        if not advanced:
            break
    return promoted


def _cancel_future_signups(
    conn: sqlite3.Connection, volunteer_id: int, on: date, reason: str
) -> int:
    """Cancel a volunteer's future live sign-ups and promote; in mutate."""
    rows = conn.execute(
        "SELECT s.id, s.opportunity_role_id FROM volunteer_signups s"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id"
        " WHERE s.volunteer_id = ? AND s.status IN ('signed_up', 'waitlisted')"
        " AND o.status IN ('open', 'closed') AND o.ends_at >= ?",
        (volunteer_id, format_datetime(datetime(on.year, on.month, on.day))),
    ).fetchall()
    for row in rows:
        conn.execute(
            "UPDATE volunteer_signups SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ? WHERE id = ?",
            (on.isoformat(), reason, int(row["id"])),
        )
    for row in rows:
        _promote_waitlist(conn, int(row["opportunity_role_id"]), on)
    return len(rows)


def cancel_signup(
    conn: sqlite3.Connection,
    actor: str,
    signup_id: int,
    *,
    on: str,
    reason: str = "",
    at: str | None = None,
) -> dict[str, Any]:
    """Cancel a sign-up; inside 24h of the shift it costs a strike."""
    signup = _signup_view(conn, signup_id)
    if signup["status"] == "cancelled":
        raise StateError(f"sign-up #{signup_id} is already cancelled", code="signup_cancelled")
    day = parse_date(on, "on")
    moment = parse_datetime(at, "at") if at else datetime(day.year, day.month, day.day, 12)
    start = parse_datetime(str(signup["starts_at"]), "starts_at")
    if moment.date() < parse_date(str(signup["signed_up_on"]), "signed_up_on"):
        raise ValidationError("a sign-up cannot be cancelled before it was made", code="bad_range")
    late = (
        signup["status"] == "signed_up"
        and start - timedelta(hours=LATE_CANCEL_HOURS) <= moment < start
    )
    strikes = LATE_CANCEL_STRIKES if late else 0
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_signups SET status = 'cancelled', cancelled_on = ?,"
            " cancel_reason = ?, strikes = strikes + ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(reason or "cancelled", "reason", max_length=500),
                strikes,
                signup_id,
            ),
        )
        promoted = _promote_waitlist(conn, int(signup["opportunity_role_id"]), day)
        suspended = _apply_strike_consequence(conn, int(signup["volunteer_id"]), day, actor)
        audit.record(
            conn,
            actor,
            "volunteers.signup_cancel",
            "volunteer_signup",
            signup_id,
            {
                "volunteer": signup["volunteer_code"],
                "strikes": strikes,
                "promoted": promoted,
                "auto_suspended": suspended,
            },
        )
    return _signup_view(conn, signup_id)


def list_signups(
    conn: sqlite3.Connection,
    *,
    volunteer_code: str | None = None,
    opportunity_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List sign-ups in shift order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if volunteer_code is not None:
        clauses.append("s.volunteer_id = ?")
        params.append(int(get_volunteer(conn, volunteer_code)["id"]))
    if opportunity_code is not None:
        clauses.append("o.id = ?")
        params.append(int(get_opportunity(conn, opportunity_code)["id"]))
    if status is not None:
        clauses.append("s.status = ?")
        params.append(_choice(status, SIGNUP_STATUSES, "status"))
    return _list(
        conn,
        "volunteer_signups s JOIN volunteer_opportunity_roles r"
        " ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id",
        clauses,
        params,
        "o.starts_at, s.id",
        lambda sid: _signup_view(conn, sid),
        id_column="s.id",
    )


# ------------------------------------------------------- attendance & strikes


def _award_milestones(conn: sqlite3.Connection, volunteer_id: int, on: date) -> list[str]:
    """Award every hours badge now earned; call inside mutate."""
    total = _credited_minutes(conn, volunteer_id)
    awarded: list[str] = []
    for threshold, badge in MILESTONE_BADGES:
        if total < threshold * 60:
            continue
        cursor = conn.execute(
            "INSERT OR IGNORE INTO volunteer_milestones (volunteer_id,"
            " threshold_hours, badge, awarded_on, total_minutes)"
            " VALUES (?, ?, ?, ?, ?)",
            (volunteer_id, threshold, badge, on.isoformat(), total),
        )
        if cursor.rowcount:
            awarded.append(badge)
    return awarded


def _apply_strike_consequence(
    conn: sqlite3.Connection, volunteer_id: int, on: date, actor: str
) -> bool:
    """Auto-suspend at the live-strike limit; call inside mutate."""
    volunteer = _volunteer_view(conn, volunteer_id)
    if volunteer["status"] != "active":
        return False
    if _live_strikes(conn, volunteer_id, on) < STRIKE_LIMIT:
        return False
    _cancel_future_signups(conn, volunteer_id, on, "auto-suspended: reliability")
    _set_status(
        conn,
        volunteer_id,
        "suspended",
        on,
        f"auto-suspended at {STRIKE_LIMIT} reliability strikes",
        suspended_from="active",
    )
    audit.record(
        conn,
        actor,
        "volunteers.auto_suspend",
        "volunteer",
        volunteer_id,
        {"code": volunteer["code"], "strikes": _live_strikes(conn, volunteer_id, on)},
    )
    return True


def record_attendance(
    conn: sqlite3.Connection,
    actor: str,
    signup_id: int,
    *,
    outcome: str,
    on: str,
    checked_in_at: str | None = None,
    checked_out_at: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Record attendance; credits minutes, strikes, badges, suspension."""
    signup = _signup_view(conn, signup_id)
    if signup["status"] != "signed_up":
        raise StateError(
            f"sign-up #{signup_id} is {signup['status']}, not confirmed",
            code="signup_not_confirmed",
        )
    if signup["attendance"] != "pending":
        raise StateError(
            f"attendance for sign-up #{signup_id} is already {signup['attendance']}",
            code="attendance_recorded",
        )
    result = _choice(outcome, ATTENDANCE_OUTCOMES, "outcome")
    day = parse_date(on, "on")
    start = parse_datetime(str(signup["starts_at"]), "starts_at")
    end = parse_datetime(str(signup["ends_at"]), "ends_at")
    if day < start.date():
        raise ValidationError("attendance cannot precede the shift", code="bad_range")
    credited = 0
    strikes = 0
    check_in = parse_datetime(checked_in_at, "checked_in_at") if checked_in_at else None
    check_out = parse_datetime(checked_out_at, "checked_out_at") if checked_out_at else None
    if result in ("attended", "late"):
        if (check_in is None) != (check_out is None):
            raise ValidationError("check-in and check-out must be given together", code="bad_range")
        if check_in is not None and check_out is not None:
            if check_out <= check_in:
                raise ValidationError("check-out must follow check-in", code="bad_range")
            if check_in.date() != start.date():
                raise ValidationError("check-in must fall on the shift date", code="bad_range")
            cap_end = end + timedelta(minutes=CREDIT_GRACE_MINUTES)
            credited = _minutes(check_in, min(check_out, cap_end))
            if credited < 1:
                raise ValidationError("credited time must be at least a minute", code="bad_range")
            if result == "attended" and check_in > start + timedelta(minutes=15):
                result = "late"
        else:
            credited = _minutes(start, end)
    else:
        if check_in is not None or check_out is not None:
            raise ValidationError(f"a {result} outcome takes no check-in times", code="bad_range")
        if result == "no_show":
            strikes = NO_SHOW_STRIKES
        if result == "excused" and not note:
            raise ValidationError("an excused absence needs a note", code="note_required")
    volunteer_id = int(signup["volunteer_id"])
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_signups SET attendance = ?, attendance_on = ?,"
            " checked_in_at = ?, checked_out_at = ?, credited_minutes = ?,"
            " strikes = strikes + ?, strike_note = ? WHERE id = ?",
            (
                result,
                day.isoformat(),
                format_datetime(check_in) if check_in else None,
                format_datetime(check_out) if check_out else None,
                credited,
                strikes,
                clean_text(note, "note", max_length=500, allow_empty=True),
                signup_id,
            ),
        )
        badges = _award_milestones(conn, volunteer_id, day) if credited else []
        suspended = _apply_strike_consequence(conn, volunteer_id, day, actor)
        audit.record(
            conn,
            actor,
            "volunteers.attendance",
            "volunteer_signup",
            signup_id,
            {
                "volunteer": signup["volunteer_code"],
                "outcome": result,
                "credited_minutes": credited,
                "strikes": strikes,
                "badges": badges,
                "auto_suspended": suspended,
            },
        )
    view = _signup_view(conn, signup_id)
    view["badges_awarded"] = badges
    view["auto_suspended"] = suspended
    return view


def void_strike(
    conn: sqlite3.Connection, actor: str, signup_id: int, *, note: str
) -> dict[str, Any]:
    """Void a sign-up's strikes on appeal; suspension is not undone."""
    signup = _signup_view(conn, signup_id)
    if int(signup["strikes"]) == 0 or int(signup["strike_voided"]):
        raise StateError(f"sign-up #{signup_id} has no live strikes", code="no_strikes")
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_signups SET strike_voided = 1, strike_note = ?" " WHERE id = ?",
            (clean_text(note, "note", max_length=500), signup_id),
        )
        audit.record(
            conn,
            actor,
            "volunteers.strike_void",
            "volunteer_signup",
            signup_id,
            {"volunteer": signup["volunteer_code"], "strikes": int(signup["strikes"])},
        )
    return _signup_view(conn, signup_id)


def list_milestones(conn: sqlite3.Connection, code: str | None = None) -> list[dict[str, Any]]:
    """Recognition badges, one volunteer's or everyone's."""
    clauses: list[str] = []
    params: list[Any] = []
    if code is not None:
        clauses.append("m.volunteer_id = ?")
        params.append(int(get_volunteer(conn, code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.*, v.code AS volunteer_code, v.full_name AS volunteer_name"
        f" FROM volunteer_milestones m JOIN volunteers v ON v.id = m.volunteer_id"
        f" {where} ORDER BY m.awarded_on, v.code, m.threshold_hours",
        params,
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------- expenses


def _claim_view(conn: sqlite3.Connection, claim_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.volunteer_id, v.code AS volunteer_code,"
        " o.code AS opportunity_code, o.starts_at AS shift_starts_at"
        " FROM volunteer_expense_claims c"
        " JOIN volunteer_signups s ON s.id = c.signup_id"
        " JOIN volunteers v ON v.id = s.volunteer_id"
        " JOIN volunteer_opportunity_roles r ON r.id = s.opportunity_role_id"
        " JOIN volunteer_opportunities o ON o.id = r.opportunity_id WHERE c.id = ?",
        (claim_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"expense claim #{claim_id} does not exist", code="claim_not_found")
    return view


def get_claim(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one expense claim by code."""
    row = conn.execute(
        "SELECT id FROM volunteer_expense_claims WHERE code = ?",
        (clean_code(code, "claim code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"expense claim {code} does not exist", code="claim_not_found")
    return _claim_view(conn, int(row["id"]))


def submit_claim(
    conn: sqlite3.Connection,
    actor: str,
    signup_id: int,
    *,
    code: str,
    kind: str,
    amount_cents: int,
    submitted_on: str,
    description: str = "",
    receipt_reference: str = "",
) -> dict[str, Any]:
    """Claim travel/meals against an attended shift, inside its cap."""
    signup = _signup_view(conn, signup_id)
    if signup["attendance"] not in ("attended", "late"):
        raise StateError("expenses need an attended shift", code="shift_not_attended")
    claim_code = clean_code(code, "claim code")
    claim_kind = _choice(kind, EXPENSE_KINDS, "kind")
    amount = bounded_int(amount_cents, "amount_cents", minimum=1, maximum=MAX_CAP_CENTS)
    submitted = parse_date(submitted_on, "submitted_on")
    shift_day = parse_datetime(str(signup["starts_at"]), "starts_at").date()
    if submitted < shift_day:
        raise ValidationError("a claim cannot precede the shift", code="bad_range")
    if submitted > shift_day + timedelta(days=EXPENSE_WINDOW_DAYS):
        raise StateError(
            f"claims close {EXPENSE_WINDOW_DAYS} days after the shift",
            code="claim_window_closed",
        )
    receipt = clean_text(receipt_reference, "receipt_reference", max_length=60, allow_empty=True)
    if amount > RECEIPT_THRESHOLD_CENTS and not receipt:
        raise ValidationError(
            "claims over $25.00 need a receipt reference", code="receipt_required"
        )
    opportunity = get_opportunity(conn, str(signup["opportunity_code"]))
    caps = {
        "travel": int(opportunity["travel_cap_cents"]),
        "meals": int(opportunity["meal_cap_cents"]),
        "other": 0,
    }
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM volunteer_expense_claims WHERE code = ?", (claim_code,)
        ).fetchone():
            raise ConflictError(f"expense claim {claim_code} already exists", code="claim_exists")
        claimed = conn.execute(
            "SELECT COALESCE(SUM(amount_cents), 0) AS total"
            " FROM volunteer_expense_claims WHERE signup_id = ? AND kind = ?"
            " AND status != 'rejected'",
            (signup_id, claim_kind),
        ).fetchone()
        if int(claimed["total"]) + amount > caps[claim_kind]:
            raise ConflictError(
                f"{claim_kind} claims would exceed the per-shift cap"
                f" of {caps[claim_kind]} cents",
                code="expense_cap_exceeded",
            )
        cursor = conn.execute(
            "INSERT INTO volunteer_expense_claims (code, signup_id, kind,"
            " amount_cents, description, receipt_reference, status,"
            " submitted_on, submitted_by) VALUES (?, ?, ?, ?, ?, ?,"
            " 'submitted', ?, ?)",
            (
                claim_code,
                signup_id,
                claim_kind,
                amount,
                clean_text(description, "description", max_length=500, allow_empty=True),
                receipt,
                submitted.isoformat(),
                actor,
            ),
        )
        claim_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "volunteers.claim_submit",
            "volunteer_expense_claim",
            claim_id,
            {
                "code": claim_code,
                "volunteer": signup["volunteer_code"],
                "kind": claim_kind,
                "amount_cents": amount,
            },
        )
    return _claim_view(conn, claim_id)


def decide_claim(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    approve: bool,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Approve or reject a claim; never by its own submitter."""
    claim = get_claim(conn, code)
    if claim["status"] != "submitted":
        raise StateError(
            f"claim {claim['code']} is already {claim['status']}", code="claim_decided"
        )
    if actor.strip().lower() == str(claim["submitted_by"]).strip().lower():
        raise StateError(
            "a claim must be decided by a different actor than its submitter",
            code="self_approval",
        )
    day = parse_date(on, "on")
    if day < parse_date(str(claim["submitted_on"]), "submitted_on"):
        raise ValidationError("a decision cannot precede submission", code="bad_range")
    if not approve and not note:
        raise ValidationError("rejecting a claim needs a note", code="note_required")
    target = "approved" if approve else "rejected"
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_expense_claims SET status = ?, decided_on = ?,"
            " decided_by = ?, decision_note = ? WHERE id = ?",
            (
                target,
                day.isoformat(),
                actor,
                clean_text(note, "note", max_length=500, allow_empty=True),
                int(claim["id"]),
            ),
        )
        audit.record(
            conn,
            actor,
            f"volunteers.claim_{target}",
            "volunteer_expense_claim",
            int(claim["id"]),
            {"code": claim["code"], "amount_cents": int(claim["amount_cents"])},
        )
    return _claim_view(conn, int(claim["id"]))


def pay_claim(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    paid_on: str,
    reference: str = "",
) -> dict[str, Any]:
    """Pay an approved claim, recording the payment reference."""
    claim = get_claim(conn, code)
    if claim["status"] != "approved":
        raise StateError(
            f"claim {claim['code']} is {claim['status']}, not approved", code="claim_not_approved"
        )
    day = parse_date(paid_on, "paid_on")
    if day < parse_date(str(claim["decided_on"]), "decided_on"):
        raise ValidationError("payment cannot precede approval", code="bad_range")
    with mutate(conn):
        conn.execute(
            "UPDATE volunteer_expense_claims SET status = 'paid', paid_on = ?,"
            " payment_reference = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(reference, "reference", max_length=60, allow_empty=True),
                int(claim["id"]),
            ),
        )
        audit.record(
            conn,
            actor,
            "volunteers.claim_paid",
            "volunteer_expense_claim",
            int(claim["id"]),
            {"code": claim["code"], "amount_cents": int(claim["amount_cents"])},
        )
    return _claim_view(conn, int(claim["id"]))


def list_claims(
    conn: sqlite3.Connection,
    *,
    volunteer_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List expense claims in submission order, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if volunteer_code is not None:
        clauses.append("s.volunteer_id = ?")
        params.append(int(get_volunteer(conn, volunteer_code)["id"]))
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, EXPENSE_STATUSES, "status"))
    return _list(
        conn,
        "volunteer_expense_claims c JOIN volunteer_signups s ON s.id = c.signup_id",
        clauses,
        params,
        "c.submitted_on, c.id",
        lambda cid: _claim_view(conn, cid),
        id_column="c.id",
    )


# -------------------------------------------------------------------- reports


def coverage_report(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """Roster coverage per opportunity role, shortfalls first."""
    clauses = ["o.status IN ('open', 'closed', 'completed')"]
    params: list[Any] = []
    if performance_id is not None:
        clauses.append("o.performance_id = ?")
        params.append(performance_id)
    if venue_code is not None:
        clauses.append("o.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    rows = conn.execute(
        "SELECT o.code AS opportunity_code, o.title, o.starts_at,"
        " o.performance_id, pr.code AS production_code, r.role, r.capacity,"
        " COALESCE(SUM(s.status = 'signed_up'), 0) AS signed_up,"
        " COALESCE(SUM(s.status = 'waitlisted'), 0) AS waitlisted,"
        " COALESCE(SUM(s.attendance IN ('attended', 'late')), 0) AS attended,"
        " COALESCE(SUM(s.attendance = 'no_show'), 0) AS no_shows"
        " FROM volunteer_opportunities o"
        " JOIN volunteer_opportunity_roles r ON r.opportunity_id = o.id"
        " LEFT JOIN volunteer_signups s ON s.opportunity_role_id = r.id"
        " LEFT JOIN performances pf ON pf.id = o.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id"
        f" WHERE {' AND '.join(clauses)}"
        " GROUP BY r.id ORDER BY o.starts_at, o.code, r.role",
        params,
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        capacity = int(entry["capacity"])
        signed = int(entry["signed_up"])
        entry["shortfall"] = max(capacity - signed, 0)
        entry["coverage_bp"] = signed * 10_000 // capacity if capacity else 0
        report.append(entry)
    report.sort(key=lambda e: (-int(e["shortfall"]), str(e["starts_at"])))
    return report


def expiry_report(
    conn: sqlite3.Connection, *, on: str, within_days: int = 90
) -> list[dict[str, Any]]:
    """Checks and training expiring inside a horizon, overdue included."""
    day = parse_date(on, "on")
    horizon = bounded_int(within_days, "within_days", minimum=0, maximum=730)
    until = (day + timedelta(days=horizon)).isoformat()
    report: list[dict[str, Any]] = []
    checks = conn.execute(
        "SELECT code, full_name, check_kind, check_expires_on FROM volunteers"
        " WHERE check_status = 'clear' AND check_expires_on IS NOT NULL"
        " AND check_expires_on <= ? AND status NOT IN ('left', 'rejected')"
        " ORDER BY check_expires_on, code",
        (until,),
    ).fetchall()
    for row in checks:
        expires = parse_date(str(row["check_expires_on"]), "check_expires_on")
        report.append(
            {
                "volunteer_code": row["code"],
                "volunteer_name": row["full_name"],
                "item": f"check:{row['check_kind']}",
                "expires_on": row["check_expires_on"],
                "days_left": (expires - day).days,
                "overdue": expires < day,
            }
        )
    training = conn.execute(
        "SELECT v.code, v.full_name, t.kind, MAX(c.expires_on) AS expires_on"
        " FROM volunteer_training_completions c"
        " JOIN volunteers v ON v.id = c.volunteer_id"
        " JOIN volunteer_training_courses t ON t.id = c.course_id"
        " WHERE c.outcome = 'passed' AND c.expires_on IS NOT NULL"
        " AND v.status NOT IN ('left', 'rejected')"
        " GROUP BY v.id, t.kind HAVING MAX(c.expires_on) <= ?"
        " ORDER BY expires_on, v.code",
        (until,),
    ).fetchall()
    for row in training:
        expires = parse_date(str(row["expires_on"]), "expires_on")
        report.append(
            {
                "volunteer_code": row["code"],
                "volunteer_name": row["full_name"],
                "item": f"training:{row['kind']}",
                "expires_on": row["expires_on"],
                "days_left": (expires - day).days,
                "overdue": expires < day,
            }
        )
    report.sort(key=lambda e: (str(e["expires_on"]), str(e["volunteer_code"]), str(e["item"])))
    return report


def hours_report(conn: sqlite3.Connection, *, starts_on: str, ends_on: str) -> list[dict[str, Any]]:
    """Credited hours, shifts and paid expenses per volunteer/period."""
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("period end cannot precede its start", code="bad_range")
    rows = conn.execute(
        "SELECT v.code AS volunteer_code, v.full_name AS volunteer_name,"
        " v.status, COUNT(s.id) AS shifts,"
        " COALESCE(SUM(s.credited_minutes), 0) AS credited_minutes"
        " FROM volunteers v LEFT JOIN volunteer_signups s"
        " ON s.volunteer_id = v.id AND s.attendance IN ('attended', 'late')"
        " AND date(s.attendance_on) BETWEEN ? AND ?"
        " GROUP BY v.id ORDER BY credited_minutes DESC, v.code",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    expenses = conn.execute(
        "SELECT s.volunteer_id, COALESCE(SUM(c.amount_cents), 0) AS paid_cents"
        " FROM volunteer_expense_claims c JOIN volunteer_signups s ON s.id = c.signup_id"
        " WHERE c.status = 'paid' AND c.paid_on BETWEEN ? AND ?"
        " GROUP BY s.volunteer_id",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    paid = {int(r["volunteer_id"]): int(r["paid_cents"]) for r in expenses}
    ids = {
        str(r["code"]): int(r["id"])
        for r in conn.execute("SELECT id, code FROM volunteers").fetchall()
    }
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        entry["credited_hours"] = int(entry["credited_minutes"]) // 60
        entry["expenses_paid_cents"] = paid.get(ids[str(entry["volunteer_code"])], 0)
        entry["starts_on"] = start.isoformat()
        entry["ends_on"] = end.isoformat()
        report.append(entry)
    return report


def reliability_report(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Attendance outcomes and live strikes per volunteer."""
    day = parse_date(on, "on")
    rows = conn.execute(
        "SELECT v.id, v.code AS volunteer_code, v.full_name AS volunteer_name,"
        " v.status,"
        " COALESCE(SUM(s.attendance IN ('attended', 'late')), 0) AS attended,"
        " COALESCE(SUM(s.attendance = 'late'), 0) AS late,"
        " COALESCE(SUM(s.attendance = 'no_show'), 0) AS no_shows,"
        " COALESCE(SUM(s.attendance = 'excused'), 0) AS excused,"
        " COALESCE(SUM(s.status = 'cancelled' AND s.strikes > 0"
        "              AND s.strike_voided = 0), 0) AS late_cancels"
        " FROM volunteers v LEFT JOIN volunteer_signups s ON s.volunteer_id = v.id"
        " GROUP BY v.id ORDER BY v.code"
    ).fetchall()
    report: list[dict[str, Any]] = []
    for row in rows:
        entry = dict(row)
        volunteer_id = int(entry.pop("id"))
        due = int(entry["attended"]) + int(entry["no_shows"]) + int(entry["excused"])
        entry["due_shifts"] = due
        entry["attendance_bp"] = int(entry["attended"]) * 10_000 // due if due else None
        entry["live_strikes"] = _live_strikes(conn, volunteer_id, day)
        entry["strike_limit"] = STRIKE_LIMIT
        report.append(entry)
    report.sort(key=lambda e: (-int(e["live_strikes"]), str(e["volunteer_code"])))
    return report
