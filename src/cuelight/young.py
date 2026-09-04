"""Young performers: licences, chaperones and permitted hours.

Casting a child is not casting a small adult. A **young performer**
(under 18) works under a **performance licence** issued by a local
authority for one production: a validity window that may not run
past the performer's eighteenth birthday, a cap on the number of
performances, a cap on hours in any week, and any conditions the
authority attached. No licence, no call — a call can only be
scheduled against a granted licence covering that date.

Every call names a licensed **chaperone** whose own licence covers
the date and who may supervise at most ``max_children`` young
performers at once. House policy layers age bands on top: latest
finish times and longest calls tighten for younger children, calls
may not start before 07:00, and a weekday call that takes a child
out of school needs a recorded school-absence approval.

Calls move scheduled -> completed / no_show / cancelled. Only
scheduled and completed calls consume the licence's performance cap
and weekly hours, so cancelling genuinely frees the allowance.
Reports cover licence expiry, a performer's remaining allowance,
chaperone load, and a production's young-company compliance.
"""

from __future__ import annotations

import sqlite3
from datetime import date, time, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_text, parse_date, parse_datetime
from cuelight.validation import choice as _choice

LICENCE_STATUSES = ("applied", "granted", "refused", "revoked", "expired")
CHAPERONE_STATUSES = ("active", "suspended", "retired")
CALL_KINDS = ("performance", "rehearsal", "fitting", "publicity")
CALL_STATUSES = ("scheduled", "completed", "no_show", "cancelled")

LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "applied": ("granted", "refused"),
    "granted": ("revoked", "expired"),
    "refused": (),
    "revoked": (),
    "expired": (),
}
CALL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "scheduled": ("completed", "no_show", "cancelled"),
    "completed": (),
    "no_show": (),
    "cancelled": (),
}

EARLIEST_START = time(7, 0)
# (age ceiling, latest finish, longest call minutes) — first match wins.
AGE_BANDS: tuple[tuple[int, time, int], ...] = (
    (12, time(22, 0), 8 * 60),
    (15, time(22, 30), 9 * 60),
    (17, time(23, 0), 10 * 60),
)


def age_on(born: date, on: date) -> int:
    """Whole years of age on a date."""
    years = on.year - born.year
    if (on.month, on.day) < (born.month, born.day):
        years -= 1
    return years


def eighteenth_birthday(born: date) -> date:
    """The date a performer stops being a young performer."""
    try:
        return born.replace(year=born.year + 18)
    except ValueError:  # 29 February
        return born.replace(year=born.year + 18, day=28)


def _band(age: int) -> tuple[time, int]:
    for ceiling, latest, longest in AGE_BANDS:
        if age <= ceiling:
            return latest, longest
    raise ValidationError("performer is 18 or over and needs no licence", code="not_young")


# ----------------------------------------------------------- young performers


def _young_view(conn: sqlite3.Connection, young_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT y.*, p.code AS person_code, p.name AS person_name,
               (SELECT COUNT(*) FROM performance_licences l
                 WHERE l.young_id = y.id AND l.status = 'granted')
                   AS granted_licences,
               (SELECT COUNT(*) FROM young_calls c
                 JOIN performance_licences l ON l.id = c.licence_id
                 WHERE l.young_id = y.id AND c.kind = 'performance'
                   AND c.status IN ('scheduled', 'completed'))
                   AS performances_booked
          FROM young_performers y
          JOIN people p ON p.id = y.person_id
         WHERE y.id = ?
        """,
        (young_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"young performer #{young_id} not found", code="young_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    born = parse_date(str(result["date_of_birth"]), "date_of_birth")
    result["eighteenth_birthday"] = eighteenth_birthday(born).isoformat()
    return result


def get_young(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    """Fetch the young-performer record for a person."""
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM young_performers WHERE person_id = ?", (int(person["id"]),)
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} has no young-performer record", code="young_not_found"
        )
    return _young_view(conn, int(row["id"]))


def register_young(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    *,
    date_of_birth: str,
    guardian_name: str,
    guardian_contact: str = "",
    school_name: str = "",
    medical_notes: str = "",
) -> dict[str, Any]:
    """Register a person as a young performer with guardian details."""
    with mutate(conn):
        person = people.get_person(conn, person_code)
        born = parse_date(date_of_birth, "date_of_birth")
        if born >= date.today():
            raise ValidationError("date_of_birth must be in the past", code="bad_dates")
        clash = conn.execute(
            "SELECT id FROM young_performers WHERE person_id = ?", (int(person["id"]),)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} is already registered as a young performer",
                code="young_exists",
            )
        cursor = conn.execute(
            "INSERT INTO young_performers (person_id, date_of_birth,"
            " guardian_name, guardian_contact, school_name, medical_notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                int(person["id"]),
                born.isoformat(),
                clean_text(guardian_name, "guardian_name"),
                clean_text(guardian_contact, "guardian_contact", allow_empty=True),
                clean_text(school_name, "school_name", allow_empty=True),
                clean_text(medical_notes, "medical_notes", allow_empty=True, max_length=500),
            ),
        )
        young_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "young.register",
            "young_performer",
            young_id,
            {"person": person["code"], "date_of_birth": born.isoformat()},
        )
    return _young_view(conn, young_id)


def list_young(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """All registered young performers, oldest first."""
    rows = conn.execute("SELECT id FROM young_performers ORDER BY date_of_birth, id").fetchall()
    return [_young_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ licences


def _licence_view(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT l.*, p.code AS person_code, p.name AS person_name,
               y.date_of_birth, pr.code AS production_code,
               (SELECT COUNT(*) FROM young_calls c
                 WHERE c.licence_id = l.id AND c.kind = 'performance'
                   AND c.status IN ('scheduled', 'completed'))
                   AS performances_used,
               (SELECT COUNT(*) FROM young_calls c
                 WHERE c.licence_id = l.id
                   AND c.status IN ('scheduled', 'completed')) AS calls_booked
          FROM performance_licences l
          JOIN young_performers y ON y.id = l.young_id
          JOIN people p ON p.id = y.person_id
          JOIN productions pr ON pr.id = l.production_id
         WHERE l.id = ?
        """,
        (licence_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"licence #{licence_id} not found", code="licence_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["performances_remaining"] = max(
        0, int(result["max_performances"]) - int(result["performances_used"])
    )
    return result


def get_licence(conn: sqlite3.Connection, licence_id: int) -> dict[str, Any]:
    """Fetch one performance licence."""
    return _licence_view(conn, licence_id)


def apply_licence(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    production_code: str,
    *,
    authority: str,
    valid_from: str,
    valid_to: str,
    max_performances: int,
    max_hours_per_week: int = 12,
    licence_ref: str = "",
    conditions: str = "",
) -> dict[str, Any]:
    """Apply for a licence; the window may not pass the 18th birthday."""
    with mutate(conn):
        young = get_young(conn, person_code)
        production = productions.get_production(conn, production_code)
        start = parse_date(valid_from, "valid_from")
        end = parse_date(valid_to, "valid_to")
        if end < start:
            raise ValidationError("valid_to is before valid_from", code="bad_range")
        bounded_int(max_performances, "max_performances", minimum=1, maximum=10_000)
        bounded_int(max_hours_per_week, "max_hours_per_week", minimum=1, maximum=60)
        born = parse_date(str(young["date_of_birth"]), "date_of_birth")
        if age_on(born, start) >= 18:
            raise ValidationError("performer is already 18 at the licence start", code="not_young")
        if end >= eighteenth_birthday(born):
            raise ValidationError(
                "licence may not run past the eighteenth birthday"
                f" ({eighteenth_birthday(born).isoformat()})",
                code="licence_past_18",
            )
        overlap = conn.execute(
            "SELECT id FROM performance_licences WHERE young_id = ?"
            " AND production_id = ? AND status IN ('applied', 'granted')"
            " AND valid_from <= ? AND valid_to >= ?",
            (int(young["id"]), int(production["id"]), end.isoformat(), start.isoformat()),
        ).fetchone()
        if overlap is not None:
            raise ConflictError(
                "an overlapping licence already exists for this production",
                code="licence_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO performance_licences (young_id, production_id,"
            " authority, licence_ref, valid_from, valid_to,"
            " max_performances, max_hours_per_week, conditions)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(young["id"]),
                int(production["id"]),
                clean_text(authority, "authority"),
                clean_text(licence_ref, "licence_ref", allow_empty=True),
                start.isoformat(),
                end.isoformat(),
                max_performances,
                max_hours_per_week,
                clean_text(conditions, "conditions", allow_empty=True, max_length=500),
            ),
        )
        licence_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "young.licence_apply",
            "performance_licence",
            licence_id,
            {"person": young["person_code"], "production": production["code"]},
        )
    return _licence_view(conn, licence_id)


def set_licence_status(
    conn: sqlite3.Connection,
    actor: str,
    licence_id: int,
    status: str,
    *,
    licence_ref: str = "",
) -> dict[str, Any]:
    """Grant, refuse, revoke or expire a licence; granting needs a ref."""
    _choice(status, LICENCE_STATUSES, "status")
    with mutate(conn):
        licence = _licence_view(conn, licence_id)
        current = str(licence["status"])
        if status not in LICENCE_TRANSITIONS[current]:
            raise StateError(f"licence cannot go from {current} to {status}", code="bad_transition")
        ref = clean_text(licence_ref, "licence_ref", allow_empty=True) or str(
            licence["licence_ref"]
        )
        if status == "granted" and not ref:
            raise ValidationError(
                "granting needs the authority's licence reference", code="ref_required"
            )
        conn.execute(
            "UPDATE performance_licences SET status = ?, licence_ref = ? WHERE id = ?",
            (status, ref, licence_id),
        )
        audit.record(
            conn,
            actor,
            "young.licence_status",
            "performance_licence",
            licence_id,
            {"status": status, "person": licence["person_code"]},
        )
    return _licence_view(conn, licence_id)


def list_licences(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List licences, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("l.young_id = ?")
        params.append(int(get_young(conn, person_code)["id"]))
    if production_code is not None:
        clauses.append("l.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("l.status = ?")
        params.append(_choice(status, LICENCE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT l.id FROM performance_licences l {where} ORDER BY l.valid_from, l.id",
        params,
    ).fetchall()
    return [_licence_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- chaperones


def _chaperone_view(conn: sqlite3.Connection, chaperone_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ch.*, p.code AS person_code, p.name AS person_name,
               (SELECT COUNT(*) FROM young_calls c
                 WHERE c.chaperone_id = ch.id
                   AND c.status IN ('scheduled', 'completed')) AS calls_booked,
               (SELECT COUNT(DISTINCT l.young_id) FROM young_calls c
                 JOIN performance_licences l ON l.id = c.licence_id
                 WHERE c.chaperone_id = ch.id
                   AND c.status IN ('scheduled', 'completed'))
                   AS children_supervised
          FROM chaperones ch
          JOIN people p ON p.id = ch.person_id
         WHERE ch.id = ?
        """,
        (chaperone_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"chaperone #{chaperone_id} not found", code="chaperone_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_chaperone(conn: sqlite3.Connection, person_code: str) -> dict[str, Any]:
    """Fetch the chaperone record for a person."""
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM chaperones WHERE person_id = ?", (int(person["id"]),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"{person['code']} is not a chaperone", code="chaperone_not_found")
    return _chaperone_view(conn, int(row["id"]))


def register_chaperone(
    conn: sqlite3.Connection,
    actor: str,
    person_code: str,
    *,
    licence_ref: str,
    valid_from: str,
    valid_to: str,
    max_children: int = 12,
) -> dict[str, Any]:
    """Register a licensed chaperone with a supervision ratio cap."""
    with mutate(conn):
        person = people.get_person(conn, person_code)
        start = parse_date(valid_from, "valid_from")
        end = parse_date(valid_to, "valid_to")
        if end < start:
            raise ValidationError("valid_to is before valid_from", code="bad_range")
        bounded_int(max_children, "max_children", minimum=1, maximum=100)
        clash = conn.execute(
            "SELECT id FROM chaperones WHERE person_id = ?", (int(person["id"]),)
        ).fetchone()
        if clash is not None:
            raise ConflictError(f"{person['code']} is already a chaperone", code="chaperone_exists")
        cursor = conn.execute(
            "INSERT INTO chaperones (person_id, licence_ref, valid_from,"
            " valid_to, max_children) VALUES (?, ?, ?, ?, ?)",
            (
                int(person["id"]),
                clean_text(licence_ref, "licence_ref"),
                start.isoformat(),
                end.isoformat(),
                max_children,
            ),
        )
        chaperone_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "young.chaperone_register",
            "chaperone",
            chaperone_id,
            {"person": person["code"], "max_children": max_children},
        )
    return _chaperone_view(conn, chaperone_id)


def set_chaperone_status(
    conn: sqlite3.Connection, actor: str, person_code: str, status: str
) -> dict[str, Any]:
    """Suspend, retire or reactivate a chaperone."""
    _choice(status, CHAPERONE_STATUSES, "status")
    with mutate(conn):
        chaperone = get_chaperone(conn, person_code)
        conn.execute(
            "UPDATE chaperones SET status = ? WHERE id = ?", (status, int(chaperone["id"]))
        )
        audit.record(
            conn,
            actor,
            "young.chaperone_status",
            "chaperone",
            int(chaperone["id"]),
            {"person": chaperone["person_code"], "status": status},
        )
    return _chaperone_view(conn, int(chaperone["id"]))


def list_chaperones(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """All chaperones with their booked load."""
    rows = conn.execute("SELECT id FROM chaperones ORDER BY id").fetchall()
    return [_chaperone_view(conn, int(row["id"])) for row in rows]


# --------------------------------------------------------------------- calls


def _call_view(conn: sqlite3.Connection, call_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name,
               pr.code AS production_code, cp.code AS chaperone_code,
               cp.name AS chaperone_name
          FROM young_calls c
          JOIN performance_licences l ON l.id = c.licence_id
          JOIN young_performers y ON y.id = l.young_id
          JOIN people p ON p.id = y.person_id
          JOIN productions pr ON pr.id = l.production_id
          JOIN chaperones ch ON ch.id = c.chaperone_id
          JOIN people cp ON cp.id = ch.person_id
         WHERE c.id = ?
        """,
        (call_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"young call #{call_id} not found", code="call_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["school_absence_approved"] = bool(result["school_absence_approved"])
    starts = parse_datetime(str(result["starts_at"]), "starts_at")
    ends = parse_datetime(str(result["ends_at"]), "ends_at")
    result["minutes"] = int((ends - starts).total_seconds() // 60)
    return result


def _week_bounds(day: date) -> tuple[date, date]:
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


def schedule_call(
    conn: sqlite3.Connection,
    actor: str,
    licence_id: int,
    chaperone_code: str,
    *,
    kind: str = "performance",
    starts_at: str,
    ends_at: str,
    performance_id: int | None = None,
    school_absence_approved: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule a call under a granted licence with a chaperone.

    Enforces, in order: licence granted and covering the date,
    performance belonging to the licensed production, age-band
    start/finish/length, school-absence approval on weekdays,
    the licence's performance cap and weekly-hours cap, the
    performer's own double-booking, and the chaperone's licence
    window, status and simultaneous-children ratio.
    """
    _choice(kind, CALL_KINDS, "kind")
    with mutate(conn):
        licence = _licence_view(conn, licence_id)
        chaperone = get_chaperone(conn, chaperone_code)
        start = parse_datetime(starts_at, "starts_at")
        end = parse_datetime(ends_at, "ends_at")
        if end <= start:
            raise ValidationError("ends_at must be after starts_at", code="bad_range")
        if start.date() != end.date():
            raise ValidationError("a young call may not cross midnight", code="bad_range")
        if licence["status"] != "granted":
            raise StateError(
                f"licence is {licence['status']}, not granted", code="licence_not_granted"
            )
        day = start.date()
        if not (str(licence["valid_from"]) <= day.isoformat() <= str(licence["valid_to"])):
            raise StateError("call date is outside the licence window", code="outside_licence")
        if performance_id is not None:
            perf = conn.execute(
                "SELECT production_id, status FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if perf is None:
                raise NotFoundError(
                    f"performance #{performance_id} not found", code="performance_not_found"
                )
            if int(perf["production_id"]) != int(licence["production_id"]):
                raise ValidationError(
                    "performance belongs to a different production", code="wrong_production"
                )
            if perf["status"] == "cancelled":
                raise StateError("performance is cancelled", code="performance_cancelled")
        born = parse_date(str(licence["date_of_birth"]), "date_of_birth")
        age = age_on(born, day)
        latest, longest = _band(age)
        minutes = int((end - start).total_seconds() // 60)
        if start.time() < EARLIEST_START:
            raise ValidationError("calls may not start before 07:00", code="too_early")
        if end.time() > latest:
            raise ValidationError(
                f"age {age} must finish by {latest.strftime('%H:%M')}", code="too_late"
            )
        if minutes > longest:
            raise ValidationError(
                f"age {age} calls are capped at {longest // 60} hours", code="call_too_long"
            )
        if day.weekday() < 5 and start.time() < time(15, 30) and not school_absence_approved:
            raise ValidationError(
                "a weekday school-hours call needs school-absence approval",
                code="school_approval_required",
            )
        if chaperone["status"] != "active":
            raise StateError(f"chaperone is {chaperone['status']}", code="chaperone_inactive")
        if not (str(chaperone["valid_from"]) <= day.isoformat() <= str(chaperone["valid_to"])):
            raise StateError(
                "chaperone licence does not cover the call date", code="chaperone_expired"
            )
        start_text = start.strftime("%Y-%m-%dT%H:%M")
        end_text = end.strftime("%Y-%m-%dT%H:%M")
        if kind == "performance" and int(licence["performances_remaining"]) <= 0:
            raise StateError("licence performance cap reached", code="performance_cap")
        monday, sunday = _week_bounds(day)
        week_rows = conn.execute(
            "SELECT starts_at, ends_at FROM young_calls WHERE licence_id = ?"
            " AND status IN ('scheduled', 'completed')"
            " AND substr(starts_at, 1, 10) BETWEEN ? AND ?",
            (licence_id, monday.isoformat(), sunday.isoformat()),
        ).fetchall()
        week_minutes = sum(
            int(
                (
                    parse_datetime(str(r["ends_at"]), "ends_at")
                    - parse_datetime(str(r["starts_at"]), "starts_at")
                ).total_seconds()
                // 60
            )
            for r in week_rows
        )
        if week_minutes + minutes > int(licence["max_hours_per_week"]) * 60:
            raise StateError(
                "weekly hours cap would be exceeded"
                f" ({week_minutes // 60}h booked of {licence['max_hours_per_week']}h)",
                code="weekly_hours_cap",
            )
        double = conn.execute(
            "SELECT c.id FROM young_calls c"
            " JOIN performance_licences l ON l.id = c.licence_id"
            " WHERE l.young_id = ? AND c.status IN ('scheduled', 'completed')"
            " AND c.starts_at < ? AND c.ends_at > ?",
            (int(licence["young_id"]), end_text, start_text),
        ).fetchone()
        if double is not None:
            raise ConflictError("performer already has an overlapping call", code="call_overlap")
        supervised = conn.execute(
            "SELECT COUNT(DISTINCT l.young_id) AS n FROM young_calls c"
            " JOIN performance_licences l ON l.id = c.licence_id"
            " WHERE c.chaperone_id = ? AND c.status IN ('scheduled', 'completed')"
            " AND c.starts_at < ? AND c.ends_at > ?",
            (int(chaperone["id"]), end_text, start_text),
        ).fetchone()
        if int(supervised["n"]) >= int(chaperone["max_children"]):
            raise ConflictError(
                f"chaperone already supervises {supervised['n']} children then",
                code="chaperone_ratio",
            )
        cursor = conn.execute(
            "INSERT INTO young_calls (licence_id, chaperone_id,"
            " performance_id, kind, starts_at, ends_at,"
            " school_absence_approved, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                licence_id,
                int(chaperone["id"]),
                performance_id,
                kind,
                start_text,
                end_text,
                int(school_absence_approved),
                clean_text(notes, "notes", allow_empty=True),
            ),
        )
        call_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "young.call_schedule",
            "young_call",
            call_id,
            {
                "person": licence["person_code"],
                "production": licence["production_code"],
                "kind": kind,
                "starts_at": start_text,
            },
        )
    return _call_view(conn, call_id)


def set_call_status(
    conn: sqlite3.Connection, actor: str, call_id: int, status: str
) -> dict[str, Any]:
    """Complete, no-show or cancel a scheduled call."""
    _choice(status, CALL_STATUSES, "status")
    with mutate(conn):
        call = _call_view(conn, call_id)
        current = str(call["status"])
        if status not in CALL_TRANSITIONS[current]:
            raise StateError(f"call cannot go from {current} to {status}", code="bad_transition")
        conn.execute("UPDATE young_calls SET status = ? WHERE id = ?", (status, call_id))
        audit.record(
            conn,
            actor,
            "young.call_status",
            "young_call",
            call_id,
            {"status": status, "person": call["person_code"]},
        )
    return _call_view(conn, call_id)


def list_calls(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List calls, optionally filtered, soonest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("l.young_id = ?")
        params.append(int(get_young(conn, person_code)["id"]))
    if production_code is not None:
        clauses.append("l.production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, CALL_STATUSES, "status"))
    if since is not None:
        clauses.append("substr(c.starts_at, 1, 10) >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("substr(c.starts_at, 1, 10) <= ?")
        params.append(parse_date(until, "until").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.id FROM young_calls c"
        f" JOIN performance_licences l ON l.id = c.licence_id {where}"
        " ORDER BY c.starts_at, c.id",
        params,
    ).fetchall()
    return [_call_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- reports


def performer_statement(
    conn: sqlite3.Connection, person_code: str, *, as_of: str
) -> dict[str, Any]:
    """One performer's licences, usage and remaining allowance."""
    young = get_young(conn, person_code)
    day = parse_date(as_of, "as_of")
    born = parse_date(str(young["date_of_birth"]), "date_of_birth")
    licences = list_licences(conn, person_code=person_code)
    monday, sunday = _week_bounds(day)
    week_calls = [
        c
        for c in list_calls(conn, person_code=person_code)
        if c["status"] in ("scheduled", "completed")
        and monday.isoformat() <= str(c["starts_at"])[:10] <= sunday.isoformat()
    ]
    return {
        "person_code": young["person_code"],
        "person_name": young["person_name"],
        "date_of_birth": young["date_of_birth"],
        "age": age_on(born, day),
        "eighteenth_birthday": young["eighteenth_birthday"],
        "guardian_name": young["guardian_name"],
        "as_of": day.isoformat(),
        "week_minutes_booked": sum(int(c["minutes"]) for c in week_calls),
        "performances_booked": young["performances_booked"],
        "licences": licences,
    }


def compliance_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> dict[str, Any]:
    """Licences expiring soon, chaperone licences, and cap pressure."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = (day + timedelta(days=within_days)).isoformat()
    expiring = [
        lic
        for lic in list_licences(conn, status="granted")
        if day.isoformat() <= str(lic["valid_to"]) <= horizon
    ]
    lapsed = [
        lic
        for lic in list_licences(conn, status="granted")
        if str(lic["valid_to"]) < day.isoformat()
    ]
    near_cap = [
        lic
        for lic in list_licences(conn, status="granted")
        if int(lic["performances_remaining"]) <= 2 and str(lic["valid_to"]) >= day.isoformat()
    ]
    chaperones_expiring = [
        ch
        for ch in list_chaperones(conn)
        if ch["status"] == "active" and day.isoformat() <= str(ch["valid_to"]) <= horizon
    ]
    upcoming = list_calls(conn, status="scheduled", since=day.isoformat(), until=horizon)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "licences_expiring": expiring,
        "licences_lapsed_but_granted": lapsed,
        "licences_near_performance_cap": near_cap,
        "chaperones_expiring": chaperones_expiring,
        "upcoming_calls": len(upcoming),
        "upcoming_performances": sum(1 for c in upcoming if c["kind"] == "performance"),
    }


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """A production's young company: licences, calls, chaperones used."""
    production = productions.get_production(conn, production_code)
    licences = list_licences(conn, production_code=production_code)
    calls = list_calls(conn, production_code=production_code)
    booked = [c for c in calls if c["status"] in ("scheduled", "completed")]
    by_kind: dict[str, int] = {}
    for call in booked:
        by_kind[str(call["kind"])] = by_kind.get(str(call["kind"]), 0) + 1
    return {
        "production_code": production["code"],
        "young_performers": len({lic["young_id"] for lic in licences}),
        "licences": licences,
        "granted": sum(1 for lic in licences if lic["status"] == "granted"),
        "calls_booked": len(booked),
        "calls_by_kind": by_kind,
        "minutes_booked": sum(int(c["minutes"]) for c in booked),
        "chaperones_used": sorted({str(c["chaperone_code"]) for c in booked}),
    }


def chaperone_load(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """Chaperone shifts and peak simultaneous children in a window."""
    start = parse_date(since, "since")
    end = parse_date(until, "until")
    if end < start:
        raise ValidationError("until is before since", code="bad_window")
    rows = conn.execute(
        """
        SELECT ch.id, p.code AS person_code, p.name AS person_name,
               ch.max_children, COUNT(c.id) AS calls,
               COUNT(DISTINCT l.young_id) AS children
          FROM chaperones ch
          JOIN people p ON p.id = ch.person_id
          LEFT JOIN young_calls c ON c.chaperone_id = ch.id
               AND c.status IN ('scheduled', 'completed')
               AND substr(c.starts_at, 1, 10) BETWEEN ? AND ?
          LEFT JOIN performance_licences l ON l.id = c.licence_id
         GROUP BY ch.id ORDER BY p.code
        """,
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    return {
        "since": start.isoformat(),
        "until": end.isoformat(),
        "chaperones": rows_list(rows),
    }
