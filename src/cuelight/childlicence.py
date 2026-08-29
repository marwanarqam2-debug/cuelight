"""Child performance licensing, chaperones and permitted hours.

A **child performer** (under 18) may only be assigned to a
performance or rehearsal under a **licence** from their local
authority: a validity window, a cap on minutes worked in any one
day, and a cap on days worked in any Monday-to-Sunday week. House
age bands layer a latest finish time on top -- the younger the
child, the earlier they must be done -- and no child works seven
days in a row: every rolling seven-day window must contain a rest
day. A **chaperone** holds their own licence with a validity window
and a ratio capacity (at most twelve children, the usual 1:12), and
the ratio is enforced across overlapping assignments: a chaperone
already supervising their full complement at that time takes no
more children.

Assignments are refused, with a typed error naming the rule, when
the licence or the chaperone's licence does not cover the date,
the finish passes the age-band limit, the day's minutes would pass
the licence cap, the week would gain a day past the weekly cap,
the rest-day rule would break, the child is already assigned at
that time, or the chaperone ratio is full. Cancelled assignments
free every allowance again.

**Sign-in/out** records the actual attendance: sign-in from an
hour before the call, sign-out after it, completing the assignment
with its actual minutes (flagged when the actual day passes the
licence cap, which a late finish can cause even when the scheduled
call complied). A scheduled assignment nobody signed into can be
marked no-show once it has ended. Reports cover licence and
chaperone-licence expiries, scheduled and actual hours by child
for a week, and a compliance digest flagging expiring licences,
children near their weekly cap, and unsigned finished calls.
"""

from __future__ import annotations

import sqlite3
from datetime import date, time, timedelta
from typing import Any

from cuelight import audit, productions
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

CHILD_STATUSES = ("active", "inactive")
LICENCE_STATUSES = ("active", "suspended", "revoked")
CHAPERONE_STATUSES = ("active", "suspended", "retired")
ASSIGNMENT_KINDS = ("performance", "rehearsal")
ASSIGNMENT_STATUSES = ("scheduled", "completed", "no_show", "cancelled")
LIVE_ASSIGNMENT_STATUSES = ("scheduled", "completed")
LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "revoked"),
    "suspended": ("active", "revoked"),
    "revoked": (),
}
CHAPERONE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "retired"),
    "suspended": ("active", "retired"),
    "retired": (),
}
# (age ceiling, latest finish) -- first match wins.
AGE_BANDS: tuple[tuple[int, time], ...] = (
    (7, time(20, 0)),
    (11, time(21, 0)),
    (15, time(22, 0)),
    (17, time(23, 0)),
)
MAX_CHILDREN_PER_CHAPERONE = 12
NEAR_CAP_BP = 8000  # 80% of the weekly minute allowance


def age_on(born: date, on: date) -> int:
    """Whole years of age on a date."""
    years = on.year - born.year
    if (on.month, on.day) < (born.month, born.day):
        years -= 1
    return years


def latest_finish(age: int) -> time:
    """The age-band latest finish time for a child of ``age``."""
    for ceiling, finish in AGE_BANDS:
        if age <= ceiling:
            return finish
    raise ValidationError(f"age {age} is not a child performer", code="not_a_child")


def week_bounds(day: date) -> tuple[date, date]:
    """The Monday and Sunday of the week containing ``day``."""
    monday = day - timedelta(days=day.weekday())
    return monday, monday + timedelta(days=6)


# ----------------------------------------------------------------- fetchers


def _child_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM child_performers WHERE code = ?",
        (clean_code(code, "child code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"child performer {code} not found", code="child_not_found")
    return dict(row)


def _licence_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, c.code AS child_code, c.name AS child_name,"
        " c.date_of_birth AS child_date_of_birth"
        " FROM child_licences l"
        " JOIN child_performers c ON c.id = l.child_id WHERE l.code = ?",
        (clean_code(code, "licence code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"licence {code} not found", code="licence_not_found")
    return dict(row)


def _chaperone_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM child_chaperones WHERE code = ?",
        (clean_code(code, "chaperone code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"chaperone {code} not found", code="chaperone_not_found")
    return dict(row)


def _assignment_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, c.code AS child_code, c.name AS child_name,"
        " c.date_of_birth AS child_date_of_birth,"
        " l.code AS licence_code, l.max_minutes_per_day,"
        " l.max_days_per_week, h.code AS chaperone_code,"
        " h.name AS chaperone_name, h.max_children,"
        " p.code AS production_code"
        " FROM child_assignments a"
        " JOIN child_performers c ON c.id = a.child_id"
        " JOIN child_licences l ON l.id = a.licence_id"
        " JOIN child_chaperones h ON h.id = a.chaperone_id"
        " JOIN productions p ON p.id = a.production_id WHERE a.code = ?",
        (clean_code(code, "assignment code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"assignment {code} not found", code="assignment_not_found")
    return dict(row)


def _live_assignments(conn: sqlite3.Connection, child_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM child_assignments"
        " WHERE child_id = ? AND status IN ('scheduled', 'completed')"
        " ORDER BY starts_at, code",
        (child_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _minutes(starts_at: str, ends_at: str) -> int:
    delta = parse_datetime(ends_at, "ends_at") - parse_datetime(starts_at, "starts_at")
    return int(delta.total_seconds()) // 60


# ----------------------------------------------------------------- children


def add_child(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    date_of_birth: str,
    registered_on: str,
    guardian_name: str = "",
    guardian_contact: str = "",
) -> dict[str, Any]:
    """Register a child performer (under 18 on the registration date)."""
    actor = require_actor(actor)
    child_code = clean_code(code, "child code")
    born = parse_date(date_of_birth, "date_of_birth")
    registered = parse_date(registered_on, "registered_on")
    age = age_on(born, registered)
    if age < 0:
        raise ValidationError(
            "date_of_birth must not be after registered_on", code="bad_date_of_birth"
        )
    if age >= 18:
        raise ValidationError(
            f"{name} is {age} on {registered_on}; child performers are under 18",
            code="not_a_child",
        )
    with mutate(conn):
        if conn.execute("SELECT id FROM child_performers WHERE code = ?", (child_code,)).fetchone():
            raise ConflictError(f"child performer {child_code} already exists", code="child_exists")
        cursor = conn.execute(
            "INSERT INTO child_performers (code, name, date_of_birth,"
            " guardian_name, guardian_contact) VALUES (?, ?, ?, ?, ?)",
            (
                child_code,
                clean_text(name, "name"),
                born.isoformat(),
                clean_text(guardian_name, "guardian_name", allow_empty=True),
                clean_text(guardian_contact, "guardian_contact", allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "childlicence.child_add",
            "child_performer",
            int(cursor.lastrowid or 0),
            {"code": child_code, "age": age},
        )
    return get_child(conn, child_code, as_of=registered_on)


def get_child(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One child performer with licence and assignment counts."""
    child = _child_record(conn, code)
    row = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM child_licences WHERE child_id = ?)"
        "   AS licences,"
        " (SELECT COUNT(*) FROM child_licences"
        "   WHERE child_id = ? AND status = 'active') AS active_licences,"
        " (SELECT COUNT(*) FROM child_assignments"
        "   WHERE child_id = ? AND status IN ('scheduled', 'completed'))"
        "   AS assignments",
        (child["id"], child["id"], child["id"]),
    ).fetchone()
    child["licences"] = int(row["licences"])
    child["active_licences"] = int(row["active_licences"])
    child["assignments"] = int(row["assignments"])
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        age = age_on(parse_date(str(child["date_of_birth"]), "date_of_birth"), on)
        child["age"] = age
        child["latest_finish"] = latest_finish(age).strftime("%H:%M") if age < 18 else None
    return child


def list_children(
    conn: sqlite3.Connection, *, status: str | None = None, as_of: str | None = None
) -> list[dict[str, Any]]:
    """Child performers by name, optionally filtered."""
    if status is not None:
        choice(status, CHILD_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM child_performers {where} ORDER BY name, code", params
    ).fetchall()
    return [get_child(conn, str(row["code"]), as_of=as_of) for row in rows]


def set_child_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate or deactivate a child performer record."""
    actor = require_actor(actor)
    choice(status, CHILD_STATUSES, "status")
    with mutate(conn):
        child = _child_record(conn, code)
        if status == child["status"]:
            raise StateError(
                f"child performer {child['code']} is already {status}", code="no_transition"
            )
        conn.execute("UPDATE child_performers SET status = ? WHERE id = ?", (status, child["id"]))
        audit.record(
            conn,
            actor,
            "childlicence.child_status",
            "child_performer",
            int(child["id"]),
            {"code": child["code"], "to": status},
        )
    return get_child(conn, code)


# ----------------------------------------------------------------- licences


def add_licence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    child_code: str,
    authority: str,
    licence_number: str,
    valid_from_on: str,
    valid_to_on: str,
    max_minutes_per_day: int,
    max_days_per_week: int,
    conditions: str = "",
) -> dict[str, Any]:
    """Record a local-authority licence for a child performer."""
    actor = require_actor(actor)
    licence_code = clean_code(code, "licence code")
    bounded_int(max_minutes_per_day, "max_minutes_per_day", minimum=30, maximum=720)
    bounded_int(max_days_per_week, "max_days_per_week", minimum=1, maximum=7)
    start = parse_date(valid_from_on, "valid_from_on")
    end = parse_date(valid_to_on, "valid_to_on")
    if end < start:
        raise ValidationError(
            "valid_to_on must not precede valid_from_on", code="bad_licence_dates"
        )
    with mutate(conn):
        child = _child_record(conn, child_code)
        born = parse_date(str(child["date_of_birth"]), "date_of_birth")
        if age_on(born, end) >= 18:
            raise ValidationError(
                "a child licence must not run past the eighteenth birthday",
                code="licence_past_eighteen",
            )
        if conn.execute("SELECT id FROM child_licences WHERE code = ?", (licence_code,)).fetchone():
            raise ConflictError(f"licence {licence_code} already exists", code="licence_exists")
        clash = conn.execute(
            "SELECT code FROM child_licences"
            " WHERE child_id = ? AND status = 'active'"
            " AND valid_from_on <= ? AND valid_to_on >= ?"
            " ORDER BY valid_from_on LIMIT 1",
            (child["id"], end.isoformat(), start.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{child['code']} already holds active licence {clash['code']}" " over those dates",
                code="licence_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO child_licences (code, child_id, authority,"
            " licence_number, valid_from_on, valid_to_on,"
            " max_minutes_per_day, max_days_per_week, conditions)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                licence_code,
                child["id"],
                clean_text(authority, "authority"),
                clean_text(licence_number, "licence_number", max_length=128),
                start.isoformat(),
                end.isoformat(),
                max_minutes_per_day,
                max_days_per_week,
                clean_text(conditions, "conditions", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "childlicence.licence_add",
            "child_licence",
            int(cursor.lastrowid or 0),
            {"code": licence_code, "child": child["code"]},
        )
    return get_licence(conn, licence_code)


def get_licence(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One licence with its assignment usage."""
    licence = _licence_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS assignments FROM child_assignments"
        " WHERE licence_id = ? AND status IN ('scheduled', 'completed')",
        (licence["id"],),
    ).fetchone()
    licence["assignments"] = int(row["assignments"])
    return licence


def list_licences(
    conn: sqlite3.Connection,
    *,
    child_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Licences in validity order, optionally filtered."""
    if status is not None:
        choice(status, LICENCE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if child_code is not None:
        clauses.append("child_id = ?")
        params.append(_child_record(conn, child_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM child_licences {where} ORDER BY valid_from_on, code",
        params,
    ).fetchall()
    return [get_licence(conn, str(row["code"])) for row in rows]


def set_licence_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reactivate or revoke a licence."""
    actor = require_actor(actor)
    choice(status, LICENCE_STATUSES, "status")
    with mutate(conn):
        licence = _licence_record(conn, code)
        if status not in LICENCE_TRANSITIONS[str(licence["status"])]:
            raise StateError(
                f"licence {licence['code']} is {licence['status']} and cannot become {status}",
                code="bad_licence_transition",
            )
        if status == "active":
            clash = conn.execute(
                "SELECT code FROM child_licences"
                " WHERE child_id = ? AND status = 'active' AND id <> ?"
                " AND valid_from_on <= ? AND valid_to_on >= ? LIMIT 1",
                (
                    licence["child_id"],
                    licence["id"],
                    licence["valid_to_on"],
                    licence["valid_from_on"],
                ),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"active licence {clash['code']} already covers those dates",
                    code="licence_overlap",
                )
        conn.execute("UPDATE child_licences SET status = ? WHERE id = ?", (status, licence["id"]))
        audit.record(
            conn,
            actor,
            "childlicence.licence_status",
            "child_licence",
            int(licence["id"]),
            {"code": licence["code"], "to": status},
        )
    return get_licence(conn, code)


# --------------------------------------------------------------- chaperones


def add_chaperone(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    licence_number: str,
    valid_from_on: str,
    valid_to_on: str,
    max_children: int = MAX_CHILDREN_PER_CHAPERONE,
) -> dict[str, Any]:
    """Register a licensed chaperone and their ratio capacity."""
    actor = require_actor(actor)
    chaperone_code = clean_code(code, "chaperone code")
    bounded_int(max_children, "max_children", minimum=1, maximum=MAX_CHILDREN_PER_CHAPERONE)
    start = parse_date(valid_from_on, "valid_from_on")
    end = parse_date(valid_to_on, "valid_to_on")
    if end < start:
        raise ValidationError(
            "valid_to_on must not precede valid_from_on", code="bad_licence_dates"
        )
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM child_chaperones WHERE code = ?", (chaperone_code,)
        ).fetchone():
            raise ConflictError(
                f"chaperone {chaperone_code} already exists", code="chaperone_exists"
            )
        cursor = conn.execute(
            "INSERT INTO child_chaperones (code, name, licence_number,"
            " valid_from_on, valid_to_on, max_children)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                chaperone_code,
                clean_text(name, "name"),
                clean_text(licence_number, "licence_number", max_length=128),
                start.isoformat(),
                end.isoformat(),
                max_children,
            ),
        )
        audit.record(
            conn,
            actor,
            "childlicence.chaperone_add",
            "child_chaperone",
            int(cursor.lastrowid or 0),
            {"code": chaperone_code, "max_children": max_children},
        )
    return get_chaperone(conn, chaperone_code)


def get_chaperone(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One chaperone with their assignment load."""
    chaperone = _chaperone_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS assignments,"
        " COUNT(DISTINCT child_id) AS children"
        " FROM child_assignments"
        " WHERE chaperone_id = ? AND status IN ('scheduled', 'completed')",
        (chaperone["id"],),
    ).fetchone()
    chaperone["assignments"] = int(row["assignments"])
    chaperone["children"] = int(row["children"])
    return chaperone


def list_chaperones(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Chaperones by name, optionally filtered."""
    if status is not None:
        choice(status, CHAPERONE_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM child_chaperones {where} ORDER BY name, code", params
    ).fetchall()
    return [get_chaperone(conn, str(row["code"])) for row in rows]


def set_chaperone_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reactivate or retire a chaperone."""
    actor = require_actor(actor)
    choice(status, CHAPERONE_STATUSES, "status")
    with mutate(conn):
        chaperone = _chaperone_record(conn, code)
        if status not in CHAPERONE_TRANSITIONS[str(chaperone["status"])]:
            raise StateError(
                f"chaperone {chaperone['code']} is {chaperone['status']}"
                f" and cannot become {status}",
                code="bad_chaperone_transition",
            )
        conn.execute(
            "UPDATE child_chaperones SET status = ? WHERE id = ?",
            (status, chaperone["id"]),
        )
        audit.record(
            conn,
            actor,
            "childlicence.chaperone_status",
            "child_chaperone",
            int(chaperone["id"]),
            {"code": chaperone["code"], "to": status},
        )
    return get_chaperone(conn, code)


# -------------------------------------------------------------- assignments


def _check_assignment_rules(
    conn: sqlite3.Connection,
    *,
    child: dict[str, Any],
    licence: dict[str, Any],
    chaperone: dict[str, Any],
    starts: Any,
    ends: Any,
) -> int:
    """Every hard rule for a new assignment; returns its minutes."""
    day = starts.date()
    if licence["status"] != "active":
        raise StateError(
            f"licence {licence['code']} is {licence['status']}", code="licence_not_active"
        )
    if int(licence["child_id"]) != int(child["id"]):
        raise ConflictError(
            f"licence {licence['code']} belongs to {licence['child_code']},"
            f" not {child['code']}",
            code="licence_child_mismatch",
        )
    if not str(licence["valid_from_on"]) <= day.isoformat() <= str(licence["valid_to_on"]):
        raise StateError(
            f"licence {licence['code']} covers {licence['valid_from_on']}"
            f" to {licence['valid_to_on']}, not {day.isoformat()}",
            code="outside_licence_validity",
        )
    if chaperone["status"] != "active":
        raise StateError(
            f"chaperone {chaperone['code']} is {chaperone['status']}",
            code="chaperone_not_active",
        )
    if not str(chaperone["valid_from_on"]) <= day.isoformat() <= str(chaperone["valid_to_on"]):
        raise StateError(
            f"chaperone {chaperone['code']} is licensed"
            f" {chaperone['valid_from_on']} to {chaperone['valid_to_on']},"
            f" not {day.isoformat()}",
            code="outside_chaperone_validity",
        )
    age = age_on(parse_date(str(child["date_of_birth"]), "date_of_birth"), day)
    if age >= 18:
        raise StateError(
            f"{child['code']} is {age} on {day.isoformat()}; no longer a child performer",
            code="not_a_child",
        )
    finish = latest_finish(age)
    if ends.time() > finish:
        raise StateError(
            f"{child['code']} is {age}; the age-band latest finish is"
            f" {finish.strftime('%H:%M')}, not {ends.strftime('%H:%M')}",
            code="past_latest_finish",
        )
    minutes = int((ends - starts).total_seconds()) // 60
    live = _live_assignments(conn, int(child["id"]))
    for other in live:
        if str(other["starts_at"]) < format_datetime(ends) and format_datetime(starts) < str(
            other["ends_at"]
        ):
            raise ConflictError(
                f"{child['code']} is already assigned on {other['code']}" f" at that time",
                code="assignment_overlap",
            )
    same_day = [item for item in live if str(item["starts_at"])[:10] == day.isoformat()]
    day_minutes = sum(_minutes(str(item["starts_at"]), str(item["ends_at"])) for item in same_day)
    if day_minutes + minutes > int(licence["max_minutes_per_day"]):
        raise StateError(
            f"{child['code']} would work {day_minutes + minutes} minutes on"
            f" {day.isoformat()}; licence {licence['code']} caps the day at"
            f" {licence['max_minutes_per_day']}",
            code="daily_hours_cap",
        )
    monday, sunday = week_bounds(day)
    week_days = {
        str(item["starts_at"])[:10]
        for item in live
        if monday.isoformat() <= str(item["starts_at"])[:10] <= sunday.isoformat()
    }
    if day.isoformat() not in week_days and len(week_days) >= int(licence["max_days_per_week"]):
        raise StateError(
            f"{child['code']} already works {len(week_days)} day(s) that week;"
            f" licence {licence['code']} caps the week at"
            f" {licence['max_days_per_week']}",
            code="weekly_days_cap",
        )
    worked = {parse_date(str(item["starts_at"])[:10], "starts_at") for item in live}
    worked.add(day)
    for offset in range(7):
        window_start = day - timedelta(days=offset)
        if all(window_start + timedelta(days=step) in worked for step in range(7)):
            raise StateError(
                f"{child['code']} would work seven days in a row from"
                f" {window_start.isoformat()}; a rest day is required",
                code="rest_day_rule",
            )
    row = conn.execute(
        "SELECT COUNT(DISTINCT child_id) AS children FROM child_assignments"
        " WHERE chaperone_id = ? AND status IN ('scheduled', 'completed')"
        " AND starts_at < ? AND ? < ends_at AND child_id <> ?",
        (
            chaperone["id"],
            format_datetime(ends),
            format_datetime(starts),
            child["id"],
        ),
    ).fetchone()
    if int(row["children"]) >= int(chaperone["max_children"]):
        raise StateError(
            f"chaperone {chaperone['code']} already supervises"
            f" {row['children']} children at that time"
            f" (ratio capacity {chaperone['max_children']})",
            code="chaperone_ratio_full",
        )
    return minutes


def add_assignment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    child_code: str,
    licence_code: str,
    chaperone_code: str,
    production_code: str,
    kind: str,
    starts_at: str,
    ends_at: str,
) -> dict[str, Any]:
    """Assign a child to a performance or rehearsal, rules enforced."""
    actor = require_actor(actor)
    assignment_code = clean_code(code, "assignment code")
    choice(kind, ASSIGNMENT_KINDS, "kind")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_assignment_times")
    if starts.date() != ends.date():
        raise ValidationError(
            "an assignment starts and finishes on one day", code="bad_assignment_times"
        )
    with mutate(conn):
        child = _child_record(conn, child_code)
        if child["status"] != "active":
            raise StateError(f"child performer {child['code']} is inactive", code="child_inactive")
        licence = _licence_record(conn, licence_code)
        chaperone = _chaperone_record(conn, chaperone_code)
        production = productions.get_production(conn, production_code)
        if production["status"] == "cancelled":
            raise StateError(
                f"production {production['code']} is cancelled", code="production_cancelled"
            )
        if conn.execute(
            "SELECT id FROM child_assignments WHERE code = ?", (assignment_code,)
        ).fetchone():
            raise ConflictError(
                f"assignment {assignment_code} already exists", code="assignment_exists"
            )
        minutes = _check_assignment_rules(
            conn,
            child=child,
            licence=licence,
            chaperone=chaperone,
            starts=starts,
            ends=ends,
        )
        cursor = conn.execute(
            "INSERT INTO child_assignments (code, child_id, licence_id,"
            " chaperone_id, production_id, kind, starts_at, ends_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                assignment_code,
                child["id"],
                licence["id"],
                chaperone["id"],
                production["id"],
                kind,
                format_datetime(starts),
                format_datetime(ends),
            ),
        )
        audit.record(
            conn,
            actor,
            "childlicence.assignment_add",
            "child_assignment",
            int(cursor.lastrowid or 0),
            {"code": assignment_code, "child": child["code"], "minutes": minutes},
        )
    return get_assignment(conn, assignment_code)


def get_assignment(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One assignment with scheduled and actual minutes."""
    assignment = _assignment_record(conn, code)
    assignment["scheduled_minutes"] = _minutes(
        str(assignment["starts_at"]), str(assignment["ends_at"])
    )
    if assignment["signed_in_at"] and assignment["signed_out_at"]:
        assignment["actual_minutes"] = _minutes(
            str(assignment["signed_in_at"]), str(assignment["signed_out_at"])
        )
    else:
        assignment["actual_minutes"] = None
    day = str(assignment["starts_at"])[:10]
    age = age_on(
        parse_date(str(assignment["child_date_of_birth"]), "date_of_birth"),
        parse_date(day, "starts_at"),
    )
    assignment["age"] = age
    assignment["latest_finish"] = latest_finish(age).strftime("%H:%M") if age < 18 else None
    return assignment


def list_assignments(
    conn: sqlite3.Connection,
    *,
    child_code: str | None = None,
    chaperone_code: str | None = None,
    production_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Assignments in call order, optionally filtered."""
    if kind is not None:
        choice(kind, ASSIGNMENT_KINDS, "kind")
    if status is not None:
        choice(status, ASSIGNMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if child_code is not None:
        clauses.append("child_id = ?")
        params.append(_child_record(conn, child_code)["id"])
    if chaperone_code is not None:
        clauses.append("chaperone_id = ?")
        params.append(_chaperone_record(conn, chaperone_code)["id"])
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM child_assignments {where} ORDER BY starts_at, code",
        params,
    ).fetchall()
    return [get_assignment(conn, str(row["code"])) for row in rows]


def cancel_assignment(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str = ""
) -> dict[str, Any]:
    """Cancel a scheduled assignment, freeing every allowance."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled" or assignment["signed_in_at"]:
            raise StateError(
                f"assignment {assignment['code']} is {assignment['status']}"
                " and cannot be cancelled",
                code="bad_assignment_transition",
            )
        conn.execute(
            "UPDATE child_assignments SET status = 'cancelled'," " cancel_reason = ? WHERE id = ?",
            (clean_reason, assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            "childlicence.assignment_cancel",
            "child_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "reason": clean_reason},
        )
    return get_assignment(conn, code)


def sign_in(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Sign a child in, from an hour before the call to its end."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled":
            raise StateError(
                f"assignment {assignment['code']} is {assignment['status']}",
                code="bad_assignment_transition",
            )
        if assignment["signed_in_at"]:
            raise StateError(
                f"{assignment['child_code']} already signed in at" f" {assignment['signed_in_at']}",
                code="already_signed_in",
            )
        starts = parse_datetime(str(assignment["starts_at"]), "starts_at")
        ends = parse_datetime(str(assignment["ends_at"]), "ends_at")
        if not starts - timedelta(hours=1) <= moment <= ends:
            raise ValidationError(
                "sign-in runs from an hour before the call to its end",
                code="bad_sign_in_time",
            )
        conn.execute(
            "UPDATE child_assignments SET signed_in_at = ? WHERE id = ?",
            (format_datetime(moment), assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            "childlicence.sign_in",
            "child_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "at": format_datetime(moment)},
        )
    return get_assignment(conn, code)


def sign_out(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Sign a child out, completing the assignment with actual minutes."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled" or not assignment["signed_in_at"]:
            raise StateError(
                f"assignment {assignment['code']} has no open sign-in",
                code="not_signed_in",
            )
        signed_in = parse_datetime(str(assignment["signed_in_at"]), "signed_in_at")
        if moment <= signed_in:
            raise ValidationError("sign-out must be after sign-in", code="bad_sign_out_time")
        ends = parse_datetime(str(assignment["ends_at"]), "ends_at")
        if moment > ends + timedelta(hours=2):
            raise ValidationError(
                "sign-out more than two hours after the call ends needs a"
                " corrected record, not a sign-out",
                code="bad_sign_out_time",
            )
        conn.execute(
            "UPDATE child_assignments SET status = 'completed'," " signed_out_at = ? WHERE id = ?",
            (format_datetime(moment), assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            "childlicence.sign_out",
            "child_assignment",
            int(assignment["id"]),
            {
                "code": assignment["code"],
                "at": format_datetime(moment),
                "actual_minutes": _minutes(
                    str(assignment["signed_in_at"]), format_datetime(moment)
                ),
            },
        )
    return get_assignment(conn, code)


def mark_no_show(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Mark a finished, never-signed-in assignment as a no-show."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled" or assignment["signed_in_at"]:
            raise StateError(
                f"assignment {assignment['code']} is {assignment['status']}"
                " and cannot be a no-show",
                code="bad_assignment_transition",
            )
        if moment < parse_datetime(str(assignment["ends_at"]), "ends_at"):
            raise ValidationError(
                "a no-show is marked once the call has ended", code="bad_no_show_time"
            )
        conn.execute(
            "UPDATE child_assignments SET status = 'no_show' WHERE id = ?",
            (assignment["id"],),
        )
        audit.record(
            conn,
            actor,
            "childlicence.no_show",
            "child_assignment",
            int(assignment["id"]),
            {"code": assignment["code"]},
        )
    return get_assignment(conn, code)


# ------------------------------------------------------------------ reports


def expiry_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 30) -> dict[str, Any]:
    """Child and chaperone licences expiring inside a window."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    horizon = on + timedelta(days=within_days)
    licences = []
    for licence in list_licences(conn, status="active"):
        expires = parse_date(str(licence["valid_to_on"]), "valid_to_on")
        if expires <= horizon:
            item = dict(licence)
            item["days_left"] = (expires - on).days
            item["expired"] = expires < on
            licences.append(item)
    chaperones = []
    for chaperone in list_chaperones(conn, status="active"):
        expires = parse_date(str(chaperone["valid_to_on"]), "valid_to_on")
        if expires <= horizon:
            item = dict(chaperone)
            item["days_left"] = (expires - on).days
            item["expired"] = expires < on
            chaperones.append(item)
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "licences": licences,
        "licence_count": len(licences),
        "chaperones": chaperones,
        "chaperone_count": len(chaperones),
        "expired_count": sum(1 for item in licences + chaperones if item["expired"]),
    }


def hours_report(conn: sqlite3.Connection, *, week_from_on: str) -> dict[str, Any]:
    """Scheduled and actual minutes by child for one Monday week."""
    monday = parse_date(week_from_on, "week_from_on")
    if monday.weekday() != 0:
        raise ValidationError("week_from_on must be a Monday", code="bad_week_start")
    sunday = monday + timedelta(days=6)
    assignments = [
        item
        for item in list_assignments(conn)
        if item["status"] in LIVE_ASSIGNMENT_STATUSES
        and monday.isoformat() <= str(item["starts_at"])[:10] <= sunday.isoformat()
    ]
    by_child: dict[str, dict[str, Any]] = {}
    for item in assignments:
        bucket = by_child.setdefault(
            str(item["child_code"]),
            {
                "child_code": item["child_code"],
                "child_name": item["child_name"],
                "licence_code": item["licence_code"],
                "max_minutes_per_day": int(item["max_minutes_per_day"]),
                "max_days_per_week": int(item["max_days_per_week"]),
                "assignments": 0,
                "days": set(),
                "scheduled_minutes": 0,
                "actual_minutes": 0,
                "completed": 0,
            },
        )
        bucket["assignments"] += 1
        bucket["days"].add(str(item["starts_at"])[:10])
        bucket["scheduled_minutes"] += int(item["scheduled_minutes"])
        if item["actual_minutes"] is not None:
            bucket["actual_minutes"] += int(item["actual_minutes"])
            bucket["completed"] += 1
    children = []
    for bucket in by_child.values():
        allowance = int(bucket["max_minutes_per_day"]) * int(bucket["max_days_per_week"])
        scheduled = int(bucket["scheduled_minutes"])
        children.append(
            {
                **{key: value for key, value in bucket.items() if key != "days"},
                "days_worked": len(bucket["days"]),
                "weekly_allowance_minutes": allowance,
                "scheduled_bp_of_allowance": (scheduled * 10_000 // allowance if allowance else 0),
                "near_cap": bool(allowance and scheduled * 10_000 >= allowance * NEAR_CAP_BP),
            }
        )
    children.sort(key=lambda item: (-int(item["scheduled_minutes"]), str(item["child_code"])))
    return {
        "week_from_on": monday.isoformat(),
        "week_to_on": sunday.isoformat(),
        "children": children,
        "child_count": len(children),
        "scheduled_minutes": sum(int(item["scheduled_minutes"]) for item in children),
        "actual_minutes": sum(int(item["actual_minutes"]) for item in children),
        "near_cap_children": sum(1 for item in children if item["near_cap"]),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen child-licensing compliance position."""
    on = parse_date(as_of, "as_of")
    expiries = expiry_report(conn, as_of=as_of, within_days=30)
    monday, _sunday = week_bounds(on)
    hours = hours_report(conn, week_from_on=monday.isoformat())
    assignments = list_assignments(conn)
    unsigned_finished = [
        item
        for item in assignments
        if item["status"] == "scheduled"
        and not item["signed_in_at"]
        and str(item["ends_at"])[:10] < on.isoformat()
    ]
    open_sign_ins = [
        item
        for item in assignments
        if item["status"] == "scheduled"
        and item["signed_in_at"]
        and str(item["ends_at"])[:10] < on.isoformat()
    ]
    attention = (
        int(expiries["licence_count"])
        + int(expiries["chaperone_count"])
        + int(hours["near_cap_children"])
        + len(unsigned_finished)
        + len(open_sign_ins)
    )
    return {
        "as_of": on.isoformat(),
        "active_children": len(list_children(conn, status="active")),
        "active_licences": len(list_licences(conn, status="active")),
        "active_chaperones": len(list_chaperones(conn, status="active")),
        "expiring_licences": int(expiries["licence_count"]),
        "expiring_chaperone_licences": int(expiries["chaperone_count"]),
        "expired_licences": int(expiries["expired_count"]),
        "week_from_on": monday.isoformat(),
        "children_this_week": int(hours["child_count"]),
        "near_cap_children": int(hours["near_cap_children"]),
        "scheduled_minutes_this_week": int(hours["scheduled_minutes"]),
        "unsigned_finished_calls": len(unsigned_finished),
        "open_sign_ins": len(open_sign_ins),
        "attention_count": attention,
    }
