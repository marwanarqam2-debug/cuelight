"""Venue security: licensed door staff, patron incidents and bans.

**Security staff** hold a licence of one kind -- door supervisor,
security guard, CCTV operator or event steward -- with a number and
an expiry date. A **door shift** covers one performance and states
the headcount required of each licence kind. Rostering checks the
licence is live for the whole shift (an expired licence cannot be
rostered), that the person's licence covers the role (a door
supervisor may fill a guard or steward post, a guard a steward
post, CCTV only its own), that the post is not already full, and
that the person neither overlaps another shift nor breaks the
eight-hour rest rule between shifts. A shift confirms only when
every post is filled.

**Patron incidents** record what happened at a venue, optionally at
a performance: kind, severity, the patron when named, and an
outcome -- warned, ejected, police called, or no action with a
reason. An ejection can found a **patron ban**: a named patron
barred from one venue from a start date to an expiry, or
indefinitely with a review date. Bans are **appealed** and decided
by someone other than the person who imposed the ban: upheld,
lifted, or reduced to an earlier expiry. A ban check answers
whether a named patron is currently barred from a venue, and why
and until when. Incidents carry **follow-up actions** with owners
and due dates, and close only once every follow-up is settled.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, venues
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

LICENCE_KINDS = ("door_supervisor", "security_guard", "cctv_operator", "event_steward")
LICENCE_COVERS: dict[str, tuple[str, ...]] = {
    "door_supervisor": ("door_supervisor", "security_guard", "event_steward"),
    "security_guard": ("security_guard", "event_steward"),
    "cctv_operator": ("cctv_operator",),
    "event_steward": ("event_steward",),
}
STAFF_STATUSES = ("active", "suspended", "left")
SHIFT_STATUSES = ("planned", "confirmed", "completed", "cancelled")
ASSIGNMENT_STATUSES = ("assigned", "withdrawn", "attended", "no_show")
INCIDENT_KINDS = (
    "disorder",
    "intoxication",
    "filming",
    "aggression",
    "medical_assist",
    "trespass",
    "other",
)
SEVERITIES = ("low", "medium", "high", "critical")
SEVERITY_RANK = {name: rank for rank, name in enumerate(SEVERITIES)}
OUTCOMES = ("warned", "ejected", "police_called", "no_action")
INCIDENT_STATUSES = ("open", "closed")
BAN_STATUSES = ("active", "lifted")
APPEAL_STATUSES = ("pending", "upheld", "lifted", "reduced")
APPEAL_DECISIONS = ("upheld", "lifted", "reduced")
FOLLOWUP_STATUSES = ("open", "done", "cancelled")
REST_MINUTES = 480


def patron_key(name: str) -> str:
    """Normalise a patron name for ban matching."""
    return " ".join(name.split()).casefold()


def licence_live_on(staff: dict[str, Any], on: date) -> bool:
    """Whether a licence is in force on a date (expiry day included)."""
    return parse_date(str(staff["licence_expires_on"]), "licence_expires_on") >= on


def ban_in_force(ban: dict[str, Any], on: date) -> bool:
    """Whether a ban bars the patron on a date."""
    if ban["status"] != "active":
        return False
    if parse_date(str(ban["starts_on"]), "starts_on") > on:
        return False
    expires = ban["expires_on"]
    return expires is None or parse_date(str(expires), "expires_on") >= on


# ----------------------------------------------------------------- fetchers


def _staff_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM security_staff WHERE code = ?",
        (clean_code(code, "security staff code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"security staff {code} not found", code="staff_not_found")
    return dict(row)


def _shift_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pf.starts_at AS performance_starts_at,"
        " pf.status AS performance_status, pr.code AS production_code,"
        " pr.runtime_minutes, pr.intervals, st.venue_id, v.code AS venue_code"
        " FROM door_shifts s"
        " JOIN performances pf ON pf.id = s.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id"
        " WHERE s.code = ?",
        (clean_code(code, "door shift code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"door shift {code} not found", code="shift_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, v.code AS venue_code, pr.code AS production_code,"
        " pf.starts_at AS performance_starts_at, ss.code AS reported_by_code,"
        " (SELECT COUNT(*) FROM incident_followups f"
        "   WHERE f.incident_id = i.id AND f.status = 'open') AS open_followups,"
        " (SELECT COUNT(*) FROM patron_bans b WHERE b.incident_id = i.id)"
        "   AS bans"
        " FROM patron_incidents i JOIN venues v ON v.id = i.venue_id"
        " LEFT JOIN performances pf ON pf.id = i.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id"
        " LEFT JOIN security_staff ss ON ss.id = i.reported_by_id"
        " WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"incident {code} not found", code="incident_not_found")
    return dict(row)


def _ban_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, v.code AS venue_code, i.code AS incident_code,"
        " (SELECT COUNT(*) FROM ban_appeals a"
        "   WHERE a.ban_id = b.id AND a.status = 'pending') AS pending_appeals"
        " FROM patron_bans b JOIN venues v ON v.id = b.venue_id"
        " LEFT JOIN patron_incidents i ON i.id = b.incident_id"
        " WHERE b.code = ?",
        (clean_code(code, "ban code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"ban {code} not found", code="ban_not_found")
    return dict(row)


def _appeal_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, b.code AS ban_code, b.patron_name, b.banned_by,"
        " b.starts_on AS ban_starts_on, b.expires_on AS ban_expires_on,"
        " v.code AS venue_code"
        " FROM ban_appeals a JOIN patron_bans b ON b.id = a.ban_id"
        " JOIN venues v ON v.id = b.venue_id WHERE a.code = ?",
        (clean_code(code, "appeal code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"appeal {code} not found", code="appeal_not_found")
    return dict(row)


def _followup_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, i.code AS incident_code, v.code AS venue_code"
        " FROM incident_followups f"
        " JOIN patron_incidents i ON i.id = f.incident_id"
        " JOIN venues v ON v.id = i.venue_id WHERE f.code = ?",
        (clean_code(code, "follow-up code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"follow-up {code} not found", code="followup_not_found")
    return dict(row)


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code, pr.runtime_minutes,"
        " pr.intervals, st.venue_id, v.code AS venue_code"
        " FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    result = dict(row)
    starts = parse_datetime(str(result["starts_at"]), "starts_at")
    minutes = int(result["runtime_minutes"]) + 20 * int(result["intervals"])
    result["ends_at"] = format_datetime(starts + timedelta(minutes=minutes))
    return result


# -------------------------------------------------------------------- staff


def add_staff(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    licence_kind: str,
    licence_number: str,
    licence_expires_on: str,
    agency: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register one licensed security worker."""
    actor = require_actor(actor)
    staff_code = clean_code(code, "security staff code")
    choice(licence_kind, LICENCE_KINDS, "licence_kind")
    number = clean_text(licence_number, "licence_number", max_length=64)
    expires = parse_date(licence_expires_on, "licence_expires_on")
    with mutate(conn):
        if conn.execute("SELECT id FROM security_staff WHERE code = ?", (staff_code,)).fetchone():
            raise ConflictError(f"security staff {staff_code} already exists", code="staff_exists")
        if conn.execute(
            "SELECT id FROM security_staff WHERE licence_number = ?", (number,)
        ).fetchone():
            raise ConflictError(
                f"licence number {number} is already registered",
                code="licence_number_exists",
            )
        cursor = conn.execute(
            "INSERT INTO security_staff (code, name, licence_kind,"
            " licence_number, licence_expires_on, agency, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                staff_code,
                clean_text(name, "name"),
                licence_kind,
                number,
                expires.isoformat(),
                clean_text(agency, "agency", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "security.staff_add",
            "security_staff",
            int(cursor.lastrowid or 0),
            {"code": staff_code, "licence_kind": licence_kind},
        )
    return get_staff(conn, staff_code)


def get_staff(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One staff record with the posts their licence covers."""
    staff = _staff_record(conn, code)
    staff["covers"] = list(LICENCE_COVERS[str(staff["licence_kind"])])
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        staff["licence_live"] = licence_live_on(staff, on)
        staff["licence_days_left"] = (
            parse_date(str(staff["licence_expires_on"]), "licence_expires_on") - on
        ).days
    return staff


def list_staff(
    conn: sqlite3.Connection,
    *,
    licence_kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Security staff in licence-expiry order, optionally filtered."""
    if licence_kind is not None:
        choice(licence_kind, LICENCE_KINDS, "licence_kind")
    if status is not None:
        choice(status, STAFF_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if licence_kind is not None:
        clauses.append("licence_kind = ?")
        params.append(licence_kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM security_staff {where}" " ORDER BY licence_expires_on, name, code",
        params,
    ).fetchall()
    return [get_staff(conn, str(row["code"]), as_of=as_of) for row in rows]


def set_staff_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate or mark a worker as left."""
    actor = require_actor(actor)
    choice(status, STAFF_STATUSES, "status")
    with mutate(conn):
        staff = _staff_record(conn, code)
        if staff["status"] == "left" and status != "left":
            raise StateError(
                f"{staff['code']} has left; register them afresh to return",
                code="staff_left",
            )
        if status == staff["status"]:
            raise StateError(f"{staff['code']} is already {status}", code="no_transition")
        if status in ("suspended", "left") and not reason.strip():
            raise ValidationError(f"marking staff {status} needs a reason", code="reason_required")
        conn.execute("UPDATE security_staff SET status = ? WHERE id = ?", (status, staff["id"]))
        audit.record(
            conn,
            actor,
            "security.staff_status",
            "security_staff",
            int(staff["id"]),
            {"code": staff["code"], "from": staff["status"], "to": status, "reason": reason},
        )
    return get_staff(conn, code)


def renew_licence(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    licence_expires_on: str,
    licence_number: str | None = None,
) -> dict[str, Any]:
    """Renew a licence to a later expiry, optionally renumbering it."""
    actor = require_actor(actor)
    expires = parse_date(licence_expires_on, "licence_expires_on")
    with mutate(conn):
        staff = _staff_record(conn, code)
        if expires <= parse_date(str(staff["licence_expires_on"]), "licence_expires_on"):
            raise ValidationError(
                "a renewal must extend the licence expiry", code="bad_renewal_date"
            )
        number = (
            clean_text(licence_number, "licence_number", max_length=64)
            if licence_number is not None
            else str(staff["licence_number"])
        )
        clash = conn.execute(
            "SELECT code FROM security_staff WHERE licence_number = ? AND id != ?",
            (number, staff["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"licence number {number} belongs to {clash['code']}",
                code="licence_number_exists",
            )
        conn.execute(
            "UPDATE security_staff SET licence_expires_on = ?," " licence_number = ? WHERE id = ?",
            (expires.isoformat(), number, staff["id"]),
        )
        audit.record(
            conn,
            actor,
            "security.staff_renew",
            "security_staff",
            int(staff["id"]),
            {"code": staff["code"], "expires_on": expires.isoformat()},
        )
    return get_staff(conn, code)


# ------------------------------------------------------------------- shifts


def create_shift(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    performance_id: int,
    starts_at: str,
    ends_at: str,
    requirements: dict[str, int],
    notes: str = "",
) -> dict[str, Any]:
    """Plan a door shift for a performance with required headcounts."""
    actor = require_actor(actor)
    shift_code = clean_code(code, "door shift code")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must fall after starts_at", code="bad_shift_times")
    if (ends - starts) > timedelta(hours=16):
        raise ValidationError("a door shift may run at most sixteen hours", code="shift_too_long")
    for kind, headcount in requirements.items():
        choice(kind, LICENCE_KINDS, "licence_kind")
        bounded_int(headcount, f"{kind} headcount", minimum=1, maximum=500)
    if not requirements:
        raise ValidationError(
            "a door shift needs at least one required post", code="no_requirements"
        )
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] == "cancelled":
            raise StateError("performance is cancelled", code="performance_cancelled")
        curtain = parse_datetime(str(performance["starts_at"]), "starts_at")
        if starts.date() != curtain.date():
            raise ValidationError(
                "a door shift falls on the performance date", code="bad_shift_date"
            )
        if starts > curtain or ends < curtain:
            raise ValidationError(
                "a door shift must cover curtain-up" f" ({performance['starts_at']})",
                code="shift_misses_curtain",
            )
        if conn.execute("SELECT id FROM door_shifts WHERE code = ?", (shift_code,)).fetchone():
            raise ConflictError(f"door shift {shift_code} already exists", code="shift_exists")
        cursor = conn.execute(
            "INSERT INTO door_shifts (code, performance_id, starts_at, ends_at,"
            " notes) VALUES (?, ?, ?, ?, ?)",
            (
                shift_code,
                performance_id,
                format_datetime(starts),
                format_datetime(ends),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        shift_id = int(cursor.lastrowid or 0)
        for kind in LICENCE_KINDS:
            if kind in requirements:
                conn.execute(
                    "INSERT INTO door_shift_requirements"
                    " (shift_id, licence_kind, headcount) VALUES (?, ?, ?)",
                    (shift_id, kind, requirements[kind]),
                )
        audit.record(
            conn,
            actor,
            "security.shift_create",
            "door_shift",
            shift_id,
            {"code": shift_code, "performance_id": performance_id, "requirements": requirements},
        )
    return get_shift(conn, shift_code)


def _shift_staffing(conn: sqlite3.Connection, shift_id: int) -> dict[str, dict[str, int]]:
    required = {
        str(row["licence_kind"]): int(row["headcount"])
        for row in conn.execute(
            "SELECT licence_kind, headcount FROM door_shift_requirements" " WHERE shift_id = ?",
            (shift_id,),
        ).fetchall()
    }
    assigned = {
        str(row["role_kind"]): int(row["n"])
        for row in conn.execute(
            "SELECT role_kind, COUNT(*) AS n FROM door_shift_assignments"
            " WHERE shift_id = ? AND status IN ('assigned', 'attended', 'no_show')"
            " GROUP BY role_kind",
            (shift_id,),
        ).fetchall()
    }
    return {
        kind: {
            "required": required.get(kind, 0),
            "assigned": assigned.get(kind, 0),
            "shortfall": max(0, required.get(kind, 0) - assigned.get(kind, 0)),
        }
        for kind in LICENCE_KINDS
        if kind in required or kind in assigned
    }


def get_shift(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One door shift with staffing against its requirements."""
    shift = _shift_record(conn, code)
    shift["staffing"] = _shift_staffing(conn, int(shift["id"]))
    shift["shortfall"] = sum(int(bucket["shortfall"]) for bucket in shift["staffing"].values())
    shift["fully_staffed"] = shift["shortfall"] == 0
    rows = conn.execute(
        "SELECT a.role_kind, a.status, ss.code AS staff_code, ss.name,"
        " ss.licence_kind, ss.licence_expires_on"
        " FROM door_shift_assignments a"
        " JOIN security_staff ss ON ss.id = a.staff_id"
        " WHERE a.shift_id = ? ORDER BY a.role_kind, ss.name",
        (shift["id"],),
    ).fetchall()
    shift["assignments"] = [dict(row) for row in rows]
    return shift


def list_shifts(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    performance_id: int | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """Door shifts in start order, optionally filtered."""
    if status is not None:
        choice(status, SHIFT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("s.status = ?")
        params.append(status)
    if performance_id is not None:
        clauses.append("s.performance_id = ?")
        params.append(performance_id)
    if venue_code is not None:
        clauses.append("st.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT s.code FROM door_shifts s"
        " JOIN performances pf ON pf.id = s.performance_id"
        " JOIN stages st ON st.id = pf.stage_id"
        f" {where} ORDER BY s.starts_at, s.code",
        params,
    ).fetchall()
    return [get_shift(conn, str(row["code"])) for row in rows]


def _check_person_free(
    conn: sqlite3.Connection,
    staff: dict[str, Any],
    starts: Any,
    ends: Any,
    *,
    exclude_shift_id: int,
) -> None:
    rows = conn.execute(
        "SELECT s.code, s.starts_at, s.ends_at FROM door_shift_assignments a"
        " JOIN door_shifts s ON s.id = a.shift_id"
        " WHERE a.staff_id = ? AND a.status = 'assigned'"
        " AND s.status IN ('planned', 'confirmed') AND s.id != ?",
        (staff["id"], exclude_shift_id),
    ).fetchall()
    for row in rows:
        other_start = parse_datetime(str(row["starts_at"]), "starts_at")
        other_end = parse_datetime(str(row["ends_at"]), "ends_at")
        if starts < other_end and other_start < ends:
            raise ConflictError(
                f"{staff['code']} already works shift {row['code']}"
                f" ({row['starts_at']} to {row['ends_at']})",
                code="shift_overlap",
            )
        gap = (
            (starts - other_end).total_seconds() // 60
            if starts >= other_end
            else (other_start - ends).total_seconds() // 60
        )
        if gap < REST_MINUTES:
            raise ConflictError(
                f"{staff['code']} would get only {int(gap)} minute(s) rest"
                f" around shift {row['code']}; {REST_MINUTES} are required",
                code="rest_rule",
            )


def assign_staff(
    conn: sqlite3.Connection,
    actor: str,
    shift_code: str,
    staff_code: str,
    *,
    role_kind: str | None = None,
) -> dict[str, Any]:
    """Roster one person onto a shift, checking licence and conflicts."""
    actor = require_actor(actor)
    if role_kind is not None:
        choice(role_kind, LICENCE_KINDS, "role_kind")
    with mutate(conn):
        shift = _shift_record(conn, shift_code)
        if shift["status"] not in ("planned", "confirmed"):
            raise StateError(
                f"door shift {shift['code']} is {shift['status']} and takes no roster",
                code="bad_shift_transition",
            )
        staff = _staff_record(conn, staff_code)
        if staff["status"] != "active":
            raise StateError(
                f"{staff['code']} is {staff['status']} and cannot be rostered",
                code="staff_not_active",
            )
        role = role_kind or str(staff["licence_kind"])
        if role not in LICENCE_COVERS[str(staff["licence_kind"])]:
            raise ConflictError(
                f"a {staff['licence_kind']} licence does not cover a {role} post",
                code="licence_kind_mismatch",
            )
        starts = parse_datetime(str(shift["starts_at"]), "starts_at")
        ends = parse_datetime(str(shift["ends_at"]), "ends_at")
        if not licence_live_on(staff, ends.date()):
            raise ConflictError(
                f"{staff['code']}'s licence expires {staff['licence_expires_on']},"
                f" before the shift ends {shift['ends_at']}",
                code="licence_expired",
            )
        existing = conn.execute(
            "SELECT status FROM door_shift_assignments" " WHERE shift_id = ? AND staff_id = ?",
            (shift["id"], staff["id"]),
        ).fetchone()
        if existing is not None and existing["status"] == "assigned":
            raise ConflictError(
                f"{staff['code']} is already rostered on {shift['code']}",
                code="already_assigned",
            )
        staffing = _shift_staffing(conn, int(shift["id"]))
        bucket = staffing.get(role)
        if bucket is None or bucket["required"] == 0:
            raise ConflictError(
                f"shift {shift['code']} requires no {role} post",
                code="role_not_required",
            )
        if bucket["assigned"] >= bucket["required"]:
            raise ConflictError(
                f"shift {shift['code']} already has its"
                f" {bucket['required']} {role} post(s) filled",
                code="role_full",
            )
        _check_person_free(conn, staff, starts, ends, exclude_shift_id=int(shift["id"]))
        if existing is not None:
            conn.execute(
                "UPDATE door_shift_assignments SET role_kind = ?,"
                " status = 'assigned' WHERE shift_id = ? AND staff_id = ?",
                (role, shift["id"], staff["id"]),
            )
        else:
            conn.execute(
                "INSERT INTO door_shift_assignments"
                " (shift_id, staff_id, role_kind) VALUES (?, ?, ?)",
                (shift["id"], staff["id"], role),
            )
        audit.record(
            conn,
            actor,
            "security.shift_assign",
            "door_shift",
            int(shift["id"]),
            {"code": shift["code"], "staff": staff["code"], "role": role},
        )
    return get_shift(conn, shift_code)


def unassign_staff(
    conn: sqlite3.Connection, actor: str, shift_code: str, staff_code: str
) -> dict[str, Any]:
    """Withdraw one person from a shift, reopening the post."""
    actor = require_actor(actor)
    with mutate(conn):
        shift = _shift_record(conn, shift_code)
        if shift["status"] not in ("planned", "confirmed"):
            raise StateError(
                f"door shift {shift['code']} is {shift['status']}",
                code="bad_shift_transition",
            )
        staff = _staff_record(conn, staff_code)
        cursor = conn.execute(
            "UPDATE door_shift_assignments SET status = 'withdrawn'"
            " WHERE shift_id = ? AND staff_id = ? AND status = 'assigned'",
            (shift["id"], staff["id"]),
        )
        if cursor.rowcount == 0:
            raise ConflictError(
                f"{staff['code']} is not rostered on {shift['code']}",
                code="not_assigned",
            )
        if shift["status"] == "confirmed":
            conn.execute(
                "UPDATE door_shifts SET status = 'planned' WHERE id = ?",
                (shift["id"],),
            )
        audit.record(
            conn,
            actor,
            "security.shift_unassign",
            "door_shift",
            int(shift["id"]),
            {"code": shift["code"], "staff": staff["code"]},
        )
    return get_shift(conn, shift_code)


def set_shift_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    at: str | None = None,
    reason: str = "",
) -> dict[str, Any]:
    """Confirm (fully staffed), complete (after the end) or cancel a shift."""
    actor = require_actor(actor)
    choice(status, ("confirmed", "completed", "cancelled"), "status")
    with mutate(conn):
        view = get_shift(conn, code)
        if view["status"] in ("completed", "cancelled"):
            raise StateError(
                f"door shift {view['code']} is {view['status']}",
                code="bad_shift_transition",
            )
        if status == view["status"]:
            raise StateError(f"door shift {view['code']} is already {status}", code="no_transition")
        if status == "confirmed" and not view["fully_staffed"]:
            raise StateError(
                f"door shift {view['code']} is {view['shortfall']} post(s) short"
                " and cannot confirm",
                code="shift_understaffed",
            )
        if status == "completed":
            if at is None:
                raise ValidationError("completing a shift needs the time", code="time_required")
            moment = parse_datetime(at, "at")
            if moment < parse_datetime(str(view["ends_at"]), "ends_at"):
                raise StateError(
                    f"door shift {view['code']} runs until {view['ends_at']}",
                    code="shift_not_finished",
                )
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status == "cancelled" and not clean_reason:
            raise ValidationError("cancelling a shift needs a reason", code="reason_required")
        conn.execute(
            "UPDATE door_shifts SET status = ?, cancel_reason = ? WHERE id = ?",
            (status, clean_reason if status == "cancelled" else "", view["id"]),
        )
        audit.record(
            conn,
            actor,
            "security.shift_status",
            "door_shift",
            int(view["id"]),
            {"code": view["code"], "from": view["status"], "to": status},
        )
    return get_shift(conn, code)


def mark_attendance(
    conn: sqlite3.Connection,
    actor: str,
    shift_code: str,
    staff_code: str,
    *,
    attended: bool,
) -> dict[str, Any]:
    """Mark a rostered person attended or no-show on a finished shift."""
    actor = require_actor(actor)
    with mutate(conn):
        shift = _shift_record(conn, shift_code)
        if shift["status"] != "completed":
            raise StateError(
                f"door shift {shift['code']} is {shift['status']};"
                " attendance lands once it completes",
                code="bad_shift_transition",
            )
        staff = _staff_record(conn, staff_code)
        outcome = "attended" if attended else "no_show"
        cursor = conn.execute(
            "UPDATE door_shift_assignments SET status = ?"
            " WHERE shift_id = ? AND staff_id = ? AND status = 'assigned'",
            (outcome, shift["id"], staff["id"]),
        )
        if cursor.rowcount == 0:
            raise ConflictError(
                f"{staff['code']} has no open roster place on {shift['code']}",
                code="not_assigned",
            )
        audit.record(
            conn,
            actor,
            "security.shift_attendance",
            "door_shift",
            int(shift["id"]),
            {"code": shift["code"], "staff": staff["code"], "outcome": outcome},
        )
    return get_shift(conn, shift_code)


# ---------------------------------------------------------------- incidents


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    occurred_at: str,
    kind: str,
    outcome: str,
    description: str,
    severity: str = "low",
    patron_name: str = "",
    outcome_reason: str = "",
    performance_id: int | None = None,
    reported_by_code: str | None = None,
) -> dict[str, Any]:
    """Record one patron incident and its outcome."""
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(kind, INCIDENT_KINDS, "kind")
    choice(severity, SEVERITIES, "severity")
    choice(outcome, OUTCOMES, "outcome")
    occurred = parse_datetime(occurred_at, "occurred_at")
    patron = clean_text(patron_name, "patron_name", allow_empty=True)
    reason = clean_text(outcome_reason, "outcome_reason", max_length=500, allow_empty=True)
    if outcome == "no_action" and not reason:
        raise ValidationError(
            "a no-action outcome needs its reason", code="outcome_reason_required"
        )
    if outcome == "ejected" and not patron:
        raise ValidationError("an ejection names the patron", code="patron_required")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if performance_id is not None:
            performance = _performance(conn, performance_id)
            if int(performance["venue_id"]) != int(venue["id"]):
                raise ValidationError(
                    "performance is at a different venue",
                    code="performance_venue_mismatch",
                )
            curtain = parse_datetime(str(performance["starts_at"]), "starts_at")
            if occurred.date() != curtain.date():
                raise ValidationError(
                    "an incident at a performance falls on its date",
                    code="bad_incident_date",
                )
        reporter_id = (
            int(_staff_record(conn, reported_by_code)["id"])
            if reported_by_code is not None
            else None
        )
        if conn.execute(
            "SELECT id FROM patron_incidents WHERE code = ?", (incident_code,)
        ).fetchone():
            raise ConflictError(f"incident {incident_code} already exists", code="incident_exists")
        cursor = conn.execute(
            "INSERT INTO patron_incidents (code, venue_id, performance_id,"
            " reported_by_id, occurred_at, kind, severity, patron_name,"
            " description, outcome, outcome_reason)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                incident_code,
                venue["id"],
                performance_id,
                reporter_id,
                format_datetime(occurred),
                kind,
                severity,
                patron,
                clean_text(description, "description", max_length=1000),
                outcome,
                reason,
            ),
        )
        audit.record(
            conn,
            actor,
            "security.incident_add",
            "patron_incident",
            int(cursor.lastrowid or 0),
            {
                "code": incident_code,
                "venue": venue["code"],
                "kind": kind,
                "severity": severity,
                "outcome": outcome,
            },
        )
    return get_incident(conn, incident_code)


def get_incident(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One incident with its follow-ups."""
    incident = _incident_record(conn, code)
    rows = conn.execute(
        "SELECT code, action, owner_name, due_on, status, completed_on"
        " FROM incident_followups WHERE incident_id = ?"
        " ORDER BY due_on, code",
        (incident["id"],),
    ).fetchall()
    incident["followups"] = [dict(row) for row in rows]
    return incident


def list_incidents(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    severity: str | None = None,
    status: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Incidents in time order, optionally filtered."""
    if kind is not None:
        choice(kind, INCIDENT_KINDS, "kind")
    if severity is not None:
        choice(severity, SEVERITIES, "severity")
    if status is not None:
        choice(status, INCIDENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if severity is not None:
        clauses.append("severity = ?")
        params.append(severity)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if performance_id is not None:
        clauses.append("performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM patron_incidents {where} ORDER BY occurred_at, code",
        params,
    ).fetchall()
    return [get_incident(conn, str(row["code"])) for row in rows]


def close_incident(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Close an incident once every follow-up is settled."""
    actor = require_actor(actor)
    closed = parse_date(on, "on")
    with mutate(conn):
        incident = _incident_record(conn, code)
        if incident["status"] == "closed":
            raise StateError(
                f"incident {incident['code']} is closed", code="bad_incident_transition"
            )
        if int(incident["open_followups"]) > 0:
            raise StateError(
                f"incident {incident['code']} still has"
                f" {incident['open_followups']} open follow-up(s)",
                code="followups_open",
            )
        occurred = parse_datetime(str(incident["occurred_at"]), "occurred_at").date()
        if closed < occurred:
            raise ValidationError(
                "an incident cannot close before it happened", code="bad_close_date"
            )
        conn.execute(
            "UPDATE patron_incidents SET status = 'closed', closed_on = ?" " WHERE id = ?",
            (closed.isoformat(), incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "security.incident_close",
            "patron_incident",
            int(incident["id"]),
            {"code": incident["code"], "on": closed.isoformat()},
        )
    return get_incident(conn, code)


# --------------------------------------------------------------------- bans


def create_ban(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    patron_name: str,
    reason: str,
    starts_on: str,
    expires_on: str | None = None,
    review_on: str | None = None,
    incident_code: str | None = None,
) -> dict[str, Any]:
    """Bar a named patron from a venue, fixed-term or indefinite."""
    actor = require_actor(actor)
    ban_code = clean_code(code, "ban code")
    patron = clean_text(patron_name, "patron_name")
    clean_reason = clean_text(reason, "reason", max_length=1000)
    starts = parse_date(starts_on, "starts_on")
    expires = parse_date(expires_on, "expires_on") if expires_on else None
    review = parse_date(review_on, "review_on") if review_on else None
    if expires is not None and expires < starts:
        raise ValidationError("expires_on must not precede starts_on", code="bad_ban_dates")
    if expires is None and review is None:
        raise ValidationError("an indefinite ban needs a review date", code="review_date_required")
    if review is not None and review < starts:
        raise ValidationError("review_on must not precede starts_on", code="bad_ban_dates")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        incident = _incident_record(conn, incident_code) if incident_code else None
        if incident is not None:
            if int(incident["venue_id"]) != int(venue["id"]):
                raise ValidationError(
                    "the incident was at a different venue",
                    code="incident_venue_mismatch",
                )
            if incident["outcome"] != "ejected":
                raise StateError(
                    f"incident {incident['code']} ended in {incident['outcome']};"
                    " only an ejection founds a ban",
                    code="incident_not_ejection",
                )
            if patron_key(str(incident["patron_name"])) != patron_key(patron):
                raise ValidationError(
                    f"the incident ejected {incident['patron_name']}, not {patron}",
                    code="patron_mismatch",
                )
        if conn.execute("SELECT id FROM patron_bans WHERE code = ?", (ban_code,)).fetchone():
            raise ConflictError(f"ban {ban_code} already exists", code="ban_exists")
        overlapping = conn.execute(
            "SELECT code, starts_on, expires_on FROM patron_bans"
            " WHERE venue_id = ? AND patron_key = ? AND status = 'active'"
            " AND starts_on <= COALESCE(?, '9999-12-31')"
            " AND COALESCE(expires_on, '9999-12-31') >= ?",
            (
                venue["id"],
                patron_key(patron),
                expires.isoformat() if expires else None,
                starts.isoformat(),
            ),
        ).fetchone()
        if overlapping is not None:
            raise ConflictError(
                f"{patron} already holds ban {overlapping['code']} at"
                f" {venue['code']} ({overlapping['starts_on']} to"
                f" {overlapping['expires_on'] or 'indefinite'})",
                code="ban_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO patron_bans (code, venue_id, incident_id, patron_name,"
            " patron_key, reason, starts_on, expires_on, review_on, banned_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                ban_code,
                venue["id"],
                int(incident["id"]) if incident else None,
                patron,
                patron_key(patron),
                clean_reason,
                starts.isoformat(),
                expires.isoformat() if expires else None,
                review.isoformat() if review else None,
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "security.ban_create",
            "patron_ban",
            int(cursor.lastrowid or 0),
            {
                "code": ban_code,
                "venue": venue["code"],
                "patron": patron,
                "expires_on": expires.isoformat() if expires else None,
            },
        )
    return get_ban(conn, ban_code)


def _ban_view(ban: dict[str, Any], as_of: date | None) -> dict[str, Any]:
    ban["indefinite"] = ban["expires_on"] is None
    if as_of is not None:
        ban["in_force"] = ban_in_force(ban, as_of)
        ban["expired"] = (
            ban["status"] == "active"
            and ban["expires_on"] is not None
            and parse_date(str(ban["expires_on"]), "expires_on") < as_of
        )
    return ban


def get_ban(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One ban with its appeals."""
    ban = _ban_record(conn, code)
    rows = conn.execute(
        "SELECT code, appealed_on, grounds, status, decided_on, decided_by,"
        " decision_reason, new_expires_on FROM ban_appeals"
        " WHERE ban_id = ? ORDER BY appealed_on, code",
        (ban["id"],),
    ).fetchall()
    ban["appeals"] = [dict(row) for row in rows]
    return _ban_view(ban, parse_date(as_of, "as_of") if as_of else None)


def list_bans(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
    patron_name: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Bans in start order, optionally filtered."""
    if status is not None:
        choice(status, BAN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if patron_name is not None:
        clauses.append("patron_key = ?")
        params.append(patron_key(clean_text(patron_name, "patron_name")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM patron_bans {where} ORDER BY starts_on, code", params
    ).fetchall()
    return [get_ban(conn, str(row["code"]), as_of=as_of) for row in rows]


def lift_ban(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Lift an active ban outright, with a reason."""
    actor = require_actor(actor)
    lifted = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        ban = _ban_record(conn, code)
        if ban["status"] != "active":
            raise StateError(f"ban {ban['code']} is {ban['status']}", code="bad_ban_transition")
        if lifted < parse_date(str(ban["starts_on"]), "starts_on"):
            raise ValidationError("a ban cannot lift before it starts", code="bad_lift_date")
        conn.execute(
            "UPDATE patron_bans SET status = 'lifted', lifted_on = ?,"
            " lift_reason = ? WHERE id = ?",
            (lifted.isoformat(), clean_reason, ban["id"]),
        )
        audit.record(
            conn,
            actor,
            "security.ban_lift",
            "patron_ban",
            int(ban["id"]),
            {"code": ban["code"], "on": lifted.isoformat()},
        )
    return get_ban(conn, code)


def check_ban(
    conn: sqlite3.Connection, *, venue_code: str, patron_name: str, on: str
) -> dict[str, Any]:
    """Whether a named patron is barred from a venue on a date, and why."""
    day = parse_date(on, "on")
    patron = clean_text(patron_name, "patron_name")
    venue = venues.get_venue(conn, venue_code)
    bans = [
        ban
        for ban in list_bans(conn, venue_code=venue_code, patron_name=patron, as_of=on)
        if ban["in_force"]
    ]
    return {
        "venue_code": venue["code"],
        "patron_name": patron,
        "on": day.isoformat(),
        "banned": bool(bans),
        "bans": [
            {
                "code": ban["code"],
                "reason": ban["reason"],
                "starts_on": ban["starts_on"],
                "expires_on": ban["expires_on"],
                "review_on": ban["review_on"],
                "indefinite": ban["indefinite"],
                "incident_code": ban["incident_code"],
            }
            for ban in bans
        ],
    }


# ------------------------------------------------------------------ appeals


def add_appeal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    ban_code: str,
    appealed_on: str,
    grounds: str,
) -> dict[str, Any]:
    """Appeal a live ban; one pending appeal per ban."""
    actor = require_actor(actor)
    appeal_code = clean_code(code, "appeal code")
    appealed = parse_date(appealed_on, "appealed_on")
    clean_grounds = clean_text(grounds, "grounds", max_length=1000)
    with mutate(conn):
        ban = _ban_record(conn, ban_code)
        if ban["status"] != "active":
            raise StateError(f"ban {ban['code']} is {ban['status']}", code="bad_ban_transition")
        if appealed < parse_date(str(ban["starts_on"]), "starts_on"):
            raise ValidationError("an appeal cannot predate the ban", code="bad_appeal_date")
        if ban["expires_on"] is not None and appealed > parse_date(
            str(ban["expires_on"]), "expires_on"
        ):
            raise ConflictError(
                f"ban {ban['code']} expired {ban['expires_on']}; nothing to appeal",
                code="ban_expired",
            )
        if conn.execute("SELECT id FROM ban_appeals WHERE code = ?", (appeal_code,)).fetchone():
            raise ConflictError(f"appeal {appeal_code} already exists", code="appeal_exists")
        if int(ban["pending_appeals"]) > 0:
            raise ConflictError(
                f"ban {ban['code']} already has a pending appeal",
                code="appeal_pending",
            )
        cursor = conn.execute(
            "INSERT INTO ban_appeals (code, ban_id, appealed_on, grounds)" " VALUES (?, ?, ?, ?)",
            (appeal_code, ban["id"], appealed.isoformat(), clean_grounds),
        )
        audit.record(
            conn,
            actor,
            "security.appeal_add",
            "ban_appeal",
            int(cursor.lastrowid or 0),
            {"code": appeal_code, "ban": ban["code"]},
        )
    return get_appeal(conn, appeal_code)


def get_appeal(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One ban appeal with its ban resolved."""
    return _appeal_record(conn, code)


def list_appeals(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    ban_code: str | None = None,
) -> list[dict[str, Any]]:
    """Ban appeals in appeal order, optionally filtered."""
    if status is not None:
        choice(status, APPEAL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("a.status = ?")
        params.append(status)
    if ban_code is not None:
        clauses.append("a.ban_id = ?")
        params.append(_ban_record(conn, ban_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT a.code FROM ban_appeals a {where}" " ORDER BY a.appealed_on, a.code",
        params,
    ).fetchall()
    return [get_appeal(conn, str(row["code"])) for row in rows]


def decide_appeal(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    outcome: str,
    *,
    on: str,
    reason: str,
    new_expires_on: str | None = None,
) -> dict[str, Any]:
    """Decide an appeal; the decider is never who imposed the ban."""
    actor = require_actor(actor)
    choice(outcome, APPEAL_DECISIONS, "outcome")
    decided = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=1000)
    with mutate(conn):
        appeal = _appeal_record(conn, code)
        if appeal["status"] != "pending":
            raise StateError(
                f"appeal {appeal['code']} is {appeal['status']}; no appeal is open",
                code="bad_appeal_transition",
            )
        if actor.casefold() == str(appeal["banned_by"]).casefold():
            raise ConflictError(
                f"{appeal['banned_by']} imposed ban {appeal['ban_code']}"
                " and cannot decide its appeal",
                code="decider_is_banner",
            )
        if decided < parse_date(str(appeal["appealed_on"]), "appealed_on"):
            raise ValidationError(
                "an appeal cannot be decided before it was made", code="bad_appeal_date"
            )
        new_expires = parse_date(new_expires_on, "new_expires_on") if new_expires_on else None
        if outcome == "reduced":
            if new_expires is None:
                raise ValidationError(
                    "a reduced ban needs its new expiry", code="new_expiry_required"
                )
            if new_expires < decided:
                raise ValidationError(
                    "the new expiry cannot precede the decision", code="bad_ban_dates"
                )
            current = appeal["ban_expires_on"]
            if current is not None and new_expires >= parse_date(str(current), "expires_on"):
                raise ValidationError(
                    f"a reduction must end before the current expiry {current}",
                    code="not_a_reduction",
                )
        elif new_expires is not None:
            raise ValidationError("only a reduced ban takes a new expiry", code="bad_ban_dates")
        conn.execute(
            "UPDATE ban_appeals SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_reason = ?, new_expires_on = ? WHERE id = ?",
            (
                outcome,
                decided.isoformat(),
                actor,
                clean_reason,
                new_expires.isoformat() if new_expires else None,
                appeal["id"],
            ),
        )
        if outcome == "lifted":
            conn.execute(
                "UPDATE patron_bans SET status = 'lifted', lifted_on = ?,"
                " lift_reason = ? WHERE id = ?",
                (decided.isoformat(), clean_reason, appeal["ban_id"]),
            )
        elif outcome == "reduced" and new_expires is not None:
            conn.execute(
                "UPDATE patron_bans SET expires_on = ?, review_on = NULL" " WHERE id = ?",
                (new_expires.isoformat(), appeal["ban_id"]),
            )
        audit.record(
            conn,
            actor,
            "security.appeal_decide",
            "ban_appeal",
            int(appeal["id"]),
            {"code": appeal["code"], "ban": appeal["ban_code"], "outcome": outcome},
        )
    return get_appeal(conn, code)


# --------------------------------------------------------------- follow-ups


def add_followup(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    incident_code: str,
    action: str,
    owner_name: str,
    due_on: str,
) -> dict[str, Any]:
    """Add a follow-up action to an open incident."""
    actor = require_actor(actor)
    followup_code = clean_code(code, "follow-up code")
    due = parse_date(due_on, "due_on")
    with mutate(conn):
        incident = _incident_record(conn, incident_code)
        if incident["status"] == "closed":
            raise StateError(
                f"incident {incident['code']} is closed", code="bad_incident_transition"
            )
        occurred = parse_datetime(str(incident["occurred_at"]), "occurred_at").date()
        if due < occurred:
            raise ValidationError(
                "a follow-up cannot fall due before the incident", code="bad_due_date"
            )
        if conn.execute(
            "SELECT id FROM incident_followups WHERE code = ?", (followup_code,)
        ).fetchone():
            raise ConflictError(f"follow-up {followup_code} already exists", code="followup_exists")
        cursor = conn.execute(
            "INSERT INTO incident_followups (code, incident_id, action,"
            " owner_name, due_on) VALUES (?, ?, ?, ?, ?)",
            (
                followup_code,
                incident["id"],
                clean_text(action, "action", max_length=1000),
                clean_text(owner_name, "owner_name"),
                due.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "security.followup_add",
            "incident_followup",
            int(cursor.lastrowid or 0),
            {"code": followup_code, "incident": incident["code"], "due_on": due.isoformat()},
        )
    return get_followup(conn, followup_code)


def get_followup(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """One follow-up, flagged overdue against a date when given."""
    followup = _followup_record(conn, code)
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        due = parse_date(str(followup["due_on"]), "due_on")
        followup["overdue"] = followup["status"] == "open" and due < on
        followup["days_overdue"] = (on - due).days if followup["overdue"] else 0
    return followup


def list_followups(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    incident_code: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Follow-ups in due order, optionally filtered."""
    if status is not None:
        choice(status, FOLLOWUP_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("f.status = ?")
        params.append(status)
    if incident_code is not None:
        clauses.append("f.incident_id = ?")
        params.append(_incident_record(conn, incident_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT f.code FROM incident_followups f {where}" " ORDER BY f.due_on, f.code",
        params,
    ).fetchall()
    return [get_followup(conn, str(row["code"]), as_of=as_of) for row in rows]


def settle_followup(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    outcome: str,
    *,
    on: str,
    note: str,
) -> dict[str, Any]:
    """Mark a follow-up done or cancelled, with a note."""
    actor = require_actor(actor)
    choice(outcome, ("done", "cancelled"), "outcome")
    settled = parse_date(on, "on")
    clean_note = clean_text(note, "note", max_length=1000)
    with mutate(conn):
        followup = _followup_record(conn, code)
        if followup["status"] != "open":
            raise StateError(
                f"follow-up {followup['code']} is {followup['status']}",
                code="bad_followup_transition",
            )
        conn.execute(
            "UPDATE incident_followups SET status = ?, completed_on = ?,"
            " completion_note = ? WHERE id = ?",
            (outcome, settled.isoformat(), clean_note, followup["id"]),
        )
        audit.record(
            conn,
            actor,
            "security.followup_settle",
            "incident_followup",
            int(followup["id"]),
            {"code": followup["code"], "outcome": outcome},
        )
    return get_followup(conn, code)


# ------------------------------------------------------------------ reports


def incident_report(
    conn: sqlite3.Connection,
    *,
    from_on: str,
    to_on: str,
    venue_code: str | None = None,
) -> dict[str, Any]:
    """Incidents over a period by kind, severity, venue and outcome."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    incidents = [
        incident
        for incident in list_incidents(conn, venue_code=venue_code)
        if start.isoformat() <= str(incident["occurred_at"])[:10] <= end.isoformat()
    ]
    by_kind: dict[str, int] = {}
    by_severity: dict[str, int] = {}
    by_venue: dict[str, int] = {}
    by_outcome: dict[str, int] = {}
    for incident in incidents:
        for bucket, key in (
            (by_kind, "kind"),
            (by_severity, "severity"),
            (by_venue, "venue_code"),
            (by_outcome, "outcome"),
        ):
            name = str(incident[key])
            bucket[name] = bucket.get(name, 0) + 1
    serious = [
        incident
        for incident in incidents
        if SEVERITY_RANK[str(incident["severity"])] >= SEVERITY_RANK["high"]
    ]
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "venue_code": venue_code.upper() if venue_code else None,
        "incidents": len(incidents),
        "by_kind": by_kind,
        "by_severity": by_severity,
        "by_venue": by_venue,
        "by_outcome": by_outcome,
        "serious": len(serious),
        "open": sum(1 for item in incidents if item["status"] == "open"),
        "ejections": by_outcome.get("ejected", 0),
        "police_called": by_outcome.get("police_called", 0),
    }


def expiring_bans_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> dict[str, Any]:
    """Active bans expiring soon, and indefinite bans due review."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = on + timedelta(days=within_days)
    expiring: list[dict[str, Any]] = []
    reviews: list[dict[str, Any]] = []
    in_force = 0
    for ban in list_bans(conn, status="active", as_of=as_of):
        if ban["in_force"]:
            in_force += 1
        expires = ban["expires_on"]
        if expires is not None:
            expiry = parse_date(str(expires), "expires_on")
            if on <= expiry <= horizon:
                expiring.append({**ban, "days_left": (expiry - on).days})
        review = ban["review_on"]
        if review is not None:
            review_day = parse_date(str(review), "review_on")
            if review_day <= horizon:
                reviews.append(
                    {
                        **ban,
                        "days_to_review": (review_day - on).days,
                        "review_overdue": review_day < on,
                    }
                )
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "in_force": in_force,
        "expiring": expiring,
        "expiring_count": len(expiring),
        "reviews_due": reviews,
        "reviews_due_count": len(reviews),
    }


def unfilled_shifts_report(
    conn: sqlite3.Connection, *, from_on: str, venue_code: str | None = None
) -> dict[str, Any]:
    """Upcoming door shifts still short of their required posts."""
    start = parse_date(from_on, "from_on")
    shifts = [
        shift
        for shift in list_shifts(conn, venue_code=venue_code)
        if shift["status"] in ("planned", "confirmed")
        and str(shift["starts_at"])[:10] >= start.isoformat()
    ]
    unfilled = [shift for shift in shifts if not shift["fully_staffed"]]
    shortfall_by_kind: dict[str, int] = {}
    for shift in unfilled:
        for kind, bucket in shift["staffing"].items():
            if int(bucket["shortfall"]):
                shortfall_by_kind[kind] = shortfall_by_kind.get(kind, 0) + int(bucket["shortfall"])
    return {
        "from_on": start.isoformat(),
        "venue_code": venue_code.upper() if venue_code else None,
        "upcoming_shifts": len(shifts),
        "unfilled": unfilled,
        "unfilled_count": len(unfilled),
        "shortfall_by_kind": shortfall_by_kind,
        "total_shortfall": sum(shortfall_by_kind.values()),
    }


def overdue_followups_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Open follow-ups past their due date, oldest first."""
    on = parse_date(as_of, "as_of")
    overdue = [item for item in list_followups(conn, status="open", as_of=as_of) if item["overdue"]]
    by_owner: dict[str, int] = {}
    for item in overdue:
        owner = str(item["owner_name"])
        by_owner[owner] = by_owner.get(owner, 0) + 1
    return {
        "as_of": on.isoformat(),
        "overdue": overdue,
        "overdue_count": len(overdue),
        "by_owner": by_owner,
        "oldest_due_on": overdue[0]["due_on"] if overdue else None,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen security position: licences, rosters, bans, follow-ups."""
    on = parse_date(as_of, "as_of")
    staff = list_staff(conn, status="active", as_of=as_of)
    expired = [item for item in staff if not item["licence_live"]]
    expiring_licences = [
        item for item in staff if item["licence_live"] and int(item["licence_days_left"]) <= 30
    ]
    unfilled = unfilled_shifts_report(conn, from_on=as_of)
    bans = expiring_bans_report(conn, as_of=as_of)
    overdue = overdue_followups_report(conn, as_of=as_of)
    open_incidents = list_incidents(conn, status="open")
    pending_appeals = list_appeals(conn, status="pending")
    attention = (
        len(expired)
        + int(unfilled["unfilled_count"])
        + int(overdue["overdue_count"])
        + len(pending_appeals)
        + sum(1 for item in bans["reviews_due"] if item["review_overdue"])
    )
    return {
        "as_of": on.isoformat(),
        "active_staff": len(staff),
        "expired_licences": expired,
        "expired_licence_count": len(expired),
        "expiring_licences": expiring_licences,
        "unfilled_shifts": unfilled["unfilled_count"],
        "total_shortfall": unfilled["total_shortfall"],
        "bans_in_force": bans["in_force"],
        "bans_expiring_soon": bans["expiring_count"],
        "reviews_due": bans["reviews_due_count"],
        "open_incidents": len(open_incidents),
        "pending_appeals": len(pending_appeals),
        "overdue_followups": overdue["overdue_count"],
        "attention_count": attention,
    }
