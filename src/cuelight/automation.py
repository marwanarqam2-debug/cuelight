"""Stage automation: axes, plotted moves, inspections, show log.

The machinery that moves the scenery. An **axis** is one driven
machine fixed to a stage -- a revolve, a lift, a wagon, a flying
bar, a trap, a turntable -- with travel limits (millimetres, or
degrees for rotary axes), a home position, a maximum speed in
units per second, a load capacity in grams and a service interval
between safety inspections. Axis codes are house-wide asset tags,
unique across stages, so a cue sheet can name ``REV1`` without
ambiguity.

A **move** is plotted per production: which axis, at what cue
point (seconds into the show), from where to where, carrying what
load. The rules are the ones automation departments live by:

- both positions must sit inside the axis travel limits, the load
  inside its capacity, and the duration at or above the fastest
  the axis may legally travel the distance (distance over maximum
  speed, rounded up) -- slower is a choice, faster is refused;
- one axis cannot be in two places at once: live moves on the same
  axis in the same production may not overlap in their cue window
  ``[cue_seconds, cue_seconds + duration)``;
- moves walk ``draft -> plotted -> approved`` (or ``cut``, which
  frees the window); approval needs an assigned operator and an
  axis that is not in maintenance;
- an operator may only be assigned, and may only run a move, while
  holding an unrevoked **certification** for that axis covering the
  performance date;
- **inspections** gate everything: a fail puts the axis into
  maintenance on the spot, a pass (or advisory, which needs a
  written note) returns it to service and sets the next expiry
  from the service interval. An axis whose latest inspection has
  failed or expired cannot be executed, however good the plot is.

Every performance leaves an **execution log**: each approved move
is recorded once per performance as completed, faulted, aborted
or skipped, by the certified operator who ran it. A fault sends
the axis back to maintenance until it passes inspection again,
and carries its repair cost. Inspection and repair money is
integer cents throughout.

Reports answer the pre-show questions: readiness for one
performance naming every blocker (unapproved moves, expired
inspections, uncertified or missing operators, an axis on the
wrong stage, a plot that does not start where the last move left
the machine), utilisation and fault rates per axis with their
inspection and repair costs, and which inspections are overdue.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

AXIS_KINDS = ("revolve", "lift", "wagon", "flying_bar", "trap", "turntable", "other")
AXIS_UNITS = ("mm", "degrees")
AXIS_STATUSES = ("active", "maintenance", "retired")
INSPECTION_RESULTS = ("pass", "advisory", "fail")
CERTIFICATION_LEVELS = ("operator", "supervisor")
MOVE_STATUSES = ("draft", "plotted", "approved", "cut")
EXECUTION_OUTCOMES = ("completed", "faulted", "aborted", "skipped")
LIVE_MOVE_STATUSES = ("draft", "plotted", "approved")


# --------------------------------------------------------------------- axes


def _axis_view(conn: sqlite3.Connection, axis_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT aa.*, st.code AS stage_code, st.name AS stage_name,
               ve.code AS venue_code,
               (SELECT COUNT(*) FROM automation_moves m
                 WHERE m.axis_id = aa.id
                   AND m.status IN ('draft', 'plotted', 'approved'))
                   AS live_move_count,
               (SELECT COUNT(*) FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id AND e.outcome = 'faulted')
                   AS fault_count
          FROM automation_axes aa
          JOIN stages st ON st.id = aa.stage_id
          JOIN venues ve ON ve.id = st.venue_id
         WHERE aa.id = ?
        """,
        (axis_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"automation axis #{axis_id} does not exist", code="axis_not_found")
    latest = _latest_inspection(conn, axis_id)
    view["last_inspection_result"] = latest["result"] if latest else None
    view["inspection_expires_on"] = latest["expires_on"] if latest else None
    return view


def get_axis(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one axis by its house-wide asset code."""
    row = conn.execute(
        "SELECT id FROM automation_axes WHERE code = ?",
        (clean_code(code, "axis code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"automation axis {code} does not exist", code="axis_not_found")
    return _axis_view(conn, int(row["id"]))


def add_axis(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    code: str,
    name: str,
    kind: str,
    min_position: int,
    max_position: int,
    max_speed: int,
    load_capacity_grams: int,
    unit: str = "mm",
    home_position: int | None = None,
    service_interval_days: int = 180,
) -> dict[str, Any]:
    """Register a driven axis fixed to a stage."""
    axis_code = clean_code(code, "axis code")
    kind = _choice(kind, AXIS_KINDS, "kind")
    unit = _choice(unit, AXIS_UNITS, "unit")
    with mutate(conn):
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] == "retired":
            raise StateError(
                f"stage {stage['code']} is retired and takes no new axes",
                code="stage_retired",
            )
        low = bounded_int(min_position, "min_position", minimum=-1_000_000, maximum=1_000_000)
        high = bounded_int(max_position, "max_position", minimum=-1_000_000, maximum=1_000_000)
        if high <= low:
            raise ValidationError(
                "max_position must be greater than min_position", code="bad_limits"
            )
        home = low if home_position is None else home_position
        if not low <= home <= high:
            raise ValidationError(
                f"home_position {home} is outside the travel limits {low}..{high}",
                code="outside_limits",
            )
        speed = bounded_int(max_speed, "max_speed", minimum=1, maximum=10_000)
        capacity = bounded_int(
            load_capacity_grams, "load_capacity_grams", minimum=1, maximum=100_000_000
        )
        interval = bounded_int(
            service_interval_days, "service_interval_days", minimum=7, maximum=3650
        )
        if conn.execute("SELECT id FROM automation_axes WHERE code = ?", (axis_code,)).fetchone():
            raise ConflictError(f"automation axis {axis_code} already exists", code="axis_exists")
        cursor = conn.execute(
            "INSERT INTO automation_axes (stage_id, code, name, kind, unit,"
            " min_position, max_position, home_position, max_speed,"
            " load_capacity_grams, service_interval_days)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stage["id"],
                axis_code,
                clean_text(name, "name"),
                kind,
                unit,
                low,
                high,
                home,
                speed,
                capacity,
                interval,
            ),
        )
        axis_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "automation.axis_add",
            "automation_axis",
            axis_id,
            {"code": axis_code, "kind": kind, "stage": stage["code"]},
        )
    return _axis_view(conn, axis_id)


def set_axis_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str | None = None,
) -> dict[str, Any]:
    """Move an axis between active, maintenance and retired.

    Retired is terminal and blocked while live moves are plotted.
    Returning from maintenance to active needs a valid inspection
    on the given date -- the paperwork, not a verbal nod.
    """
    status = _choice(status, AXIS_STATUSES, "status")
    with mutate(conn):
        axis = get_axis(conn, code)
        current = str(axis["status"])
        if status == current:
            raise StateError(f"{axis['code']} is already {status}", code="bad_transition")
        if current == "retired":
            raise StateError(f"{axis['code']} is retired; that is final", code="bad_transition")
        if status == "retired" and int(axis["live_move_count"]) > 0:
            raise StateError(
                f"{axis['code']} still has {axis['live_move_count']} live move(s) plotted",
                code="axis_has_moves",
            )
        if status == "active" and current == "maintenance":
            if on is None:
                raise ValidationError(
                    "returning an axis to service needs the date to check"
                    " its inspection against (--on)",
                    code="date_required",
                )
            blocker = _inspection_blocker(conn, int(axis["id"]), parse_date(on, "on"))
            if blocker is not None:
                raise StateError(
                    f"{axis['code']} cannot return to service: {blocker}",
                    code="inspection_invalid",
                )
        conn.execute("UPDATE automation_axes SET status = ? WHERE id = ?", (status, axis["id"]))
        audit.record(
            conn,
            actor,
            "automation.axis_status",
            "automation_axis",
            int(axis["id"]),
            {"from": current, "to": status},
        )
    return _axis_view(conn, int(axis["id"]))


def list_axes(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    stage_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List axes, optionally by stage, kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if stage_code is not None:
        if venue_code is None:
            raise ValidationError("filtering by stage also needs its venue", code="venue_required")
        clauses.append("aa.stage_id = ?")
        params.append(venues.get_stage(conn, venue_code, stage_code)["id"])
    elif venue_code is not None:
        clauses.append("st.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if kind is not None:
        clauses.append("aa.kind = ?")
        params.append(_choice(kind, AXIS_KINDS, "kind"))
    if status is not None:
        clauses.append("aa.status = ?")
        params.append(_choice(status, AXIS_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT aa.id FROM automation_axes aa"
        f" JOIN stages st ON st.id = aa.stage_id {where} ORDER BY aa.code",
        params,
    ).fetchall()
    return [_axis_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------- inspections


def _latest_inspection(conn: sqlite3.Connection, axis_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT ai.*, pe.code AS inspector_code
          FROM automation_inspections ai
          JOIN people pe ON pe.id = ai.inspector_id
         WHERE ai.axis_id = ?
         ORDER BY ai.inspected_on DESC, ai.id DESC LIMIT 1
        """,
        (axis_id,),
    ).fetchone()
    return row_dict(row)


def _inspection_blocker(conn: sqlite3.Connection, axis_id: int, on: date) -> str | None:
    """Why the axis may not run on ``on``, or ``None`` if it may."""
    latest = _latest_inspection(conn, axis_id)
    if latest is None:
        return "it has never been inspected"
    if latest["result"] == "fail":
        return f"its latest inspection failed on {latest['inspected_on']}"
    expires = str(latest["expires_on"])
    if expires < on.isoformat():
        return f"its inspection expired on {expires}"
    return None


def add_inspection(
    conn: sqlite3.Connection,
    actor: str,
    *,
    axis_code: str,
    inspector_code: str,
    inspected_on: str,
    result: str,
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record a safety inspection; a fail grounds the axis at once.

    A pass or advisory sets the expiry one service interval out
    and returns a grounded axis to service. Inspections are
    recorded in date order so the latest row is always the truth.
    """
    result = _choice(result, INSPECTION_RESULTS, "result")
    with mutate(conn):
        axis = get_axis(conn, axis_code)
        if axis["status"] == "retired":
            raise StateError(f"{axis['code']} is retired and is not inspected", code="axis_retired")
        inspector = people.get_person(conn, inspector_code)
        inspected = parse_date(inspected_on, "inspected_on")
        cost = bounded_int(cost_cents, "cost_cents", minimum=0, maximum=10_000_000)
        note_text = clean_text(notes, "notes", max_length=1000, allow_empty=True)
        if result in ("advisory", "fail") and not note_text:
            raise ValidationError(
                f"a {result} inspection needs a written note", code="note_required"
            )
        latest = _latest_inspection(conn, int(axis["id"]))
        if latest is not None and inspected.isoformat() < str(latest["inspected_on"]):
            raise ValidationError(
                f"inspections are recorded in date order; the latest is"
                f" {latest['inspected_on']}",
                code="out_of_order",
            )
        expires: date | None = None
        if result in ("pass", "advisory"):
            expires = inspected + timedelta(days=int(axis["service_interval_days"]))
        cursor = conn.execute(
            "INSERT INTO automation_inspections (axis_id, inspector_id,"
            " inspected_on, result, expires_on, cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                axis["id"],
                inspector["id"],
                inspected.isoformat(),
                result,
                expires.isoformat() if expires else None,
                cost,
                note_text,
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        if result == "fail":
            conn.execute(
                "UPDATE automation_axes SET status = 'maintenance' WHERE id = ?",
                (axis["id"],),
            )
        elif axis["status"] == "maintenance":
            conn.execute(
                "UPDATE automation_axes SET status = 'active' WHERE id = ?",
                (axis["id"],),
            )
        audit.record(
            conn,
            actor,
            "automation.inspection_add",
            "automation_axis",
            int(axis["id"]),
            {"result": result, "inspected_on": inspected.isoformat()},
        )
    row = conn.execute(
        "SELECT ai.*, aa.code AS axis_code, pe.code AS inspector_code"
        " FROM automation_inspections ai"
        " JOIN automation_axes aa ON aa.id = ai.axis_id"
        " JOIN people pe ON pe.id = ai.inspector_id WHERE ai.id = ?",
        (inspection_id,),
    ).fetchone()
    view = row_dict(row)
    view = require_not_none(view, "view")
    return view


def list_inspections(
    conn: sqlite3.Connection,
    *,
    axis_code: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """List inspections, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if axis_code is not None:
        clauses.append("ai.axis_id = ?")
        params.append(get_axis(conn, axis_code)["id"])
    if result is not None:
        clauses.append("ai.result = ?")
        params.append(_choice(result, INSPECTION_RESULTS, "result"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT ai.*, aa.code AS axis_code, pe.code AS inspector_code"
        " FROM automation_inspections ai"
        " JOIN automation_axes aa ON aa.id = ai.axis_id"
        " JOIN people pe ON pe.id = ai.inspector_id"
        f" {where} ORDER BY ai.inspected_on DESC, ai.id DESC",
        params,
    ).fetchall()
    return rows_list(rows)


# ----------------------------------------------------------- certifications


def _certification_view(conn: sqlite3.Connection, certification_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ac.*, aa.code AS axis_code, pe.code AS person_code,
               pe.name AS person_name
          FROM automation_certifications ac
          JOIN automation_axes aa ON aa.id = ac.axis_id
          JOIN people pe ON pe.id = ac.person_id
         WHERE ac.id = ?
        """,
        (certification_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"certification #{certification_id} does not exist",
            code="certification_not_found",
        )
    return view


def _certified_on(conn: sqlite3.Connection, axis_id: int, person_id: int, on: date) -> bool:
    row = conn.execute(
        "SELECT id FROM automation_certifications"
        " WHERE axis_id = ? AND person_id = ? AND revoked_on IS NULL"
        " AND certified_on <= ? AND expires_on >= ?",
        (axis_id, person_id, on.isoformat(), on.isoformat()),
    ).fetchone()
    return row is not None


def _holds_certification(conn: sqlite3.Connection, axis_id: int, person_id: int) -> bool:
    row = conn.execute(
        "SELECT id FROM automation_certifications"
        " WHERE axis_id = ? AND person_id = ? AND revoked_on IS NULL",
        (axis_id, person_id),
    ).fetchone()
    return row is not None


def certify_operator(
    conn: sqlite3.Connection,
    actor: str,
    *,
    axis_code: str,
    person_code: str,
    certified_on: str,
    expires_on: str,
    level: str = "operator",
) -> dict[str, Any]:
    """Certify a person to run one axis for a date range."""
    level = _choice(level, CERTIFICATION_LEVELS, "level")
    with mutate(conn):
        axis = get_axis(conn, axis_code)
        if axis["status"] == "retired":
            raise StateError(
                f"{axis['code']} is retired; nobody is certified on it", code="axis_retired"
            )
        person = people.get_person(conn, person_code)
        certified = parse_date(certified_on, "certified_on")
        expires = parse_date(expires_on, "expires_on")
        if expires <= certified:
            raise ValidationError(
                "certification expiry must follow the certification date",
                code="bad_range",
            )
        clash = conn.execute(
            "SELECT id FROM automation_certifications"
            " WHERE axis_id = ? AND person_id = ? AND revoked_on IS NULL"
            " AND certified_on <= ? AND expires_on >= ?",
            (axis["id"], person["id"], expires.isoformat(), certified.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds a certification on"
                f" {axis['code']} overlapping those dates",
                code="certification_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO automation_certifications (axis_id, person_id,"
            " level, certified_on, expires_on) VALUES (?, ?, ?, ?, ?)",
            (
                axis["id"],
                person["id"],
                level,
                certified.isoformat(),
                expires.isoformat(),
            ),
        )
        certification_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "automation.certify",
            "automation_axis",
            int(axis["id"]),
            {"person": person["code"], "level": level},
        )
    return _certification_view(conn, certification_id)


def revoke_certification(
    conn: sqlite3.Connection, actor: str, certification_id: int, *, revoked_on: str
) -> dict[str, Any]:
    """Revoke a certification; the operator stops running the axis."""
    with mutate(conn):
        certification = _certification_view(conn, certification_id)
        if certification["revoked_on"] is not None:
            raise StateError(
                f"certification #{certification_id} was already revoked on"
                f" {certification['revoked_on']}",
                code="already_revoked",
            )
        revoked = parse_date(revoked_on, "revoked_on")
        if revoked.isoformat() < str(certification["certified_on"]):
            raise ValidationError(
                "revocation cannot precede the certification date", code="bad_range"
            )
        conn.execute(
            "UPDATE automation_certifications SET revoked_on = ? WHERE id = ?",
            (revoked.isoformat(), certification_id),
        )
        audit.record(
            conn,
            actor,
            "automation.certification_revoke",
            "automation_axis",
            int(certification["axis_id"]),
            {"certification": certification_id, "person": certification["person_code"]},
        )
    return _certification_view(conn, certification_id)


def list_certifications(
    conn: sqlite3.Connection,
    *,
    axis_code: str | None = None,
    person_code: str | None = None,
) -> list[dict[str, Any]]:
    """List operator certifications by axis and/or person."""
    clauses: list[str] = []
    params: list[Any] = []
    if axis_code is not None:
        clauses.append("ac.axis_id = ?")
        params.append(get_axis(conn, axis_code)["id"])
    if person_code is not None:
        clauses.append("ac.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT ac.id FROM automation_certifications ac" f" {where} ORDER BY ac.expires_on, ac.id",
        params,
    ).fetchall()
    return [_certification_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- moves


def _move_view(conn: sqlite3.Connection, move_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT am.*, pr.code AS production_code, aa.code AS axis_code,
               aa.kind AS axis_kind, aa.unit AS axis_unit,
               aa.stage_id AS axis_stage_id, aa.status AS axis_status,
               pe.code AS operator_code,
               (SELECT COUNT(*) FROM automation_executions e
                 WHERE e.move_id = am.id) AS execution_count
          FROM automation_moves am
          JOIN productions pr ON pr.id = am.production_id
          JOIN automation_axes aa ON aa.id = am.axis_id
          LEFT JOIN people pe ON pe.id = am.operator_id
         WHERE am.id = ?
        """,
        (move_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"automation move #{move_id} does not exist", code="move_not_found")
    view["distance"] = abs(int(view["to_position"]) - int(view["from_position"]))
    view["ends_seconds"] = int(view["cue_seconds"]) + int(view["duration_seconds"])
    return view


def get_move(conn: sqlite3.Connection, move_id: int) -> dict[str, Any]:
    """Fetch one plotted move by id."""
    return _move_view(conn, move_id)


def _require_operator(
    conn: sqlite3.Connection, axis: dict[str, Any], person_code: str
) -> dict[str, Any]:
    person = people.get_person(conn, person_code)
    if not _holds_certification(conn, int(axis["id"]), int(person["id"])):
        raise StateError(
            f"{person['code']} holds no certification for {axis['code']}",
            code="operator_uncertified",
        )
    return person


def add_move(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    axis_code: str,
    cue_label: str,
    cue_seconds: int,
    from_position: int,
    to_position: int,
    duration_seconds: int | None = None,
    load_grams: int = 0,
    operator_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Plot one move for a production, inside every axis limit.

    The duration defaults to the fastest legal travel time; a
    slower cue is a choice, a faster one is refused. The cue
    window may not overlap another live move on the same axis in
    the same production.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        axis = get_axis(conn, axis_code)
        if axis["status"] == "retired":
            raise StateError(f"{axis['code']} is retired and takes no moves", code="axis_retired")
        if production["stage_id"] is not None and int(production["stage_id"]) != int(
            axis["stage_id"]
        ):
            raise ConflictError(
                f"{axis['code']} is fixed to another stage than" f" {production['code']} plays on",
                code="stage_mismatch",
            )
        cue = bounded_int(cue_seconds, "cue_seconds", minimum=0, maximum=86_400)
        for field, position in (
            ("from_position", from_position),
            ("to_position", to_position),
        ):
            if not int(axis["min_position"]) <= position <= int(axis["max_position"]):
                raise ValidationError(
                    f"{field} {position} is outside {axis['code']} travel"
                    f" limits {axis['min_position']}..{axis['max_position']}"
                    f" {axis['unit']}",
                    code="outside_limits",
                )
        if from_position == to_position:
            raise ValidationError(
                "a move must travel: from and to positions are the same",
                code="no_travel",
            )
        load = bounded_int(load_grams, "load_grams", minimum=0, maximum=100_000_000)
        if load > int(axis["load_capacity_grams"]):
            raise ValidationError(
                f"load {load}g exceeds {axis['code']} capacity" f" {axis['load_capacity_grams']}g",
                code="overloaded",
            )
        distance = abs(to_position - from_position)
        fastest = -(-distance // int(axis["max_speed"]))
        duration = bounded_int(
            duration_seconds if duration_seconds is not None else fastest,
            "duration_seconds",
            minimum=1,
            maximum=3600,
        )
        if duration < fastest:
            raise ValidationError(
                f"{distance} {axis['unit']} at most {axis['max_speed']}"
                f" {axis['unit']}/s needs at least {fastest}s, not {duration}s",
                code="too_fast",
            )
        operator_id: int | None = None
        if operator_code is not None:
            operator_id = int(_require_operator(conn, axis, operator_code)["id"])
        clash = conn.execute(
            "SELECT id, cue_label FROM automation_moves"
            " WHERE axis_id = ? AND production_id = ?"
            " AND status IN ('draft', 'plotted', 'approved')"
            " AND cue_seconds < ? AND ? < cue_seconds + duration_seconds",
            (axis["id"], production["id"], cue + duration, cue),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{axis['code']} already moves at cue {clash['cue_label']}"
                f" (move #{clash['id']}) overlapping {cue}s..{cue + duration}s",
                code="move_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO automation_moves (production_id, axis_id,"
            " operator_id, cue_label, cue_seconds, from_position,"
            " to_position, duration_seconds, load_grams, status, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'draft', ?)",
            (
                production["id"],
                axis["id"],
                operator_id,
                clean_text(cue_label, "cue_label", max_length=40),
                cue,
                from_position,
                to_position,
                duration,
                load,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        move_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "automation.move_add",
            "automation_move",
            move_id,
            {
                "production": production["code"],
                "axis": axis["code"],
                "cue_seconds": cue,
                "duration_seconds": duration,
            },
        )
    return _move_view(conn, move_id)


def list_moves(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    axis_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List plotted moves in cue order (the plot sheet)."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("am.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if axis_code is not None:
        clauses.append("am.axis_id = ?")
        params.append(get_axis(conn, axis_code)["id"])
    if status is not None:
        clauses.append("am.status = ?")
        params.append(_choice(status, MOVE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT am.id FROM automation_moves am {where}" " ORDER BY am.cue_seconds, am.id",
        params,
    ).fetchall()
    return [_move_view(conn, int(row["id"])) for row in rows]


_MOVE_TRANSITIONS = {
    "draft": ("plotted", "cut"),
    "plotted": ("draft", "approved", "cut"),
    "approved": ("cut",),
    "cut": (),
}


def set_move_status(
    conn: sqlite3.Connection, actor: str, move_id: int, status: str
) -> dict[str, Any]:
    """Walk a move draft -> plotted -> approved, or cut it.

    Approval is the safety gate: an operator must be assigned and
    the axis must be in service. Cutting frees the cue window.
    """
    status = _choice(status, MOVE_STATUSES, "status")
    with mutate(conn):
        move = _move_view(conn, move_id)
        current = str(move["status"])
        if status not in _MOVE_TRANSITIONS[current]:
            raise StateError(
                f"move #{move_id} is {current}; it cannot become {status}",
                code="bad_transition",
            )
        if status == "approved":
            if move["operator_id"] is None:
                raise StateError(
                    f"move #{move_id} has no operator assigned; it cannot" " be approved",
                    code="operator_missing",
                )
            if move["axis_status"] != "active":
                raise StateError(
                    f"{move['axis_code']} is {move['axis_status']}; its"
                    " moves cannot be approved",
                    code="axis_not_active",
                )
        conn.execute("UPDATE automation_moves SET status = ? WHERE id = ?", (status, move_id))
        audit.record(
            conn,
            actor,
            "automation.move_status",
            "automation_move",
            move_id,
            {"from": current, "to": status},
        )
    return _move_view(conn, move_id)


def assign_operator(
    conn: sqlite3.Connection, actor: str, move_id: int, person_code: str
) -> dict[str, Any]:
    """Assign a certified operator to a draft or plotted move."""
    with mutate(conn):
        move = _move_view(conn, move_id)
        if move["status"] not in ("draft", "plotted"):
            raise StateError(
                f"move #{move_id} is {move['status']}; its operator is settled",
                code="bad_transition",
            )
        axis = _axis_view(conn, int(move["axis_id"]))
        operator = _require_operator(conn, axis, person_code)
        conn.execute(
            "UPDATE automation_moves SET operator_id = ? WHERE id = ?",
            (operator["id"], move_id),
        )
        audit.record(
            conn,
            actor,
            "automation.move_operator",
            "automation_move",
            move_id,
            {"operator": operator["code"]},
        )
    return _move_view(conn, move_id)


# --------------------------------------------------------------- executions


def _execution_view(conn: sqlite3.Connection, execution_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ae.*, am.cue_label, am.production_id, aa.code AS axis_code,
               pr.code AS production_code, pe.code AS operator_code,
               pf.starts_at AS performance_starts_at
          FROM automation_executions ae
          JOIN automation_moves am ON am.id = ae.move_id
          JOIN automation_axes aa ON aa.id = am.axis_id
          JOIN productions pr ON pr.id = am.production_id
          JOIN people pe ON pe.id = ae.operator_id
          JOIN performances pf ON pf.id = ae.performance_id
         WHERE ae.id = ?
        """,
        (execution_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"automation execution #{execution_id} does not exist",
            code="execution_not_found",
        )
    return view


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"performance #{performance_id} does not exist",
            code="performance_not_found",
        )
    return view


def log_execution(
    conn: sqlite3.Connection,
    actor: str,
    *,
    move_id: int,
    performance_id: int,
    executed_at: str,
    outcome: str,
    operator_code: str | None = None,
    actual_duration_seconds: int | None = None,
    repair_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Log one approved move as run in one performance.

    The performance must be the move's production on the axis's
    stage, the axis in service with a valid inspection on the
    performance date, and the operator certified on that date.
    A fault grounds the axis until it passes inspection again.
    """
    outcome = _choice(outcome, EXECUTION_OUTCOMES, "outcome")
    with mutate(conn):
        move = _move_view(conn, move_id)
        if move["status"] != "approved":
            raise StateError(
                f"move #{move_id} is {move['status']}; only approved moves run",
                code="move_not_approved",
            )
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(move["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} is {performance['production_code']},"
                f" not {move['production_code']}",
                code="performance_mismatch",
            )
        if int(performance["stage_id"]) != int(move["axis_stage_id"]):
            raise ConflictError(
                f"{move['axis_code']} is fixed to another stage than"
                f" performance #{performance_id} plays on",
                code="stage_mismatch",
            )
        if move["axis_status"] != "active":
            raise StateError(
                f"{move['axis_code']} is {move['axis_status']} and does not run",
                code="axis_not_active",
            )
        show_date = parse_datetime(str(performance["starts_at"]), "starts_at").date()
        blocker = _inspection_blocker(conn, int(move["axis_id"]), show_date)
        if blocker is not None:
            raise StateError(
                f"{move['axis_code']} may not run on {show_date}: {blocker}",
                code="inspection_invalid",
            )
        if operator_code is not None:
            operator = people.get_person(conn, operator_code)
        elif move["operator_id"] is not None:
            operator = {"id": move["operator_id"], "code": move["operator_code"]}
        else:  # pragma: no cover - approval already requires an operator
            raise StateError(f"move #{move_id} has no operator", code="operator_missing")
        if not _certified_on(conn, int(move["axis_id"]), int(operator["id"]), show_date):
            raise StateError(
                f"{operator['code']} holds no certification for"
                f" {move['axis_code']} covering {show_date}",
                code="operator_uncertified",
            )
        note_text = clean_text(notes, "notes", max_length=1000, allow_empty=True)
        if outcome in ("faulted", "aborted", "skipped") and not note_text:
            raise ValidationError(f"a {outcome} move needs a written note", code="note_required")
        repair = bounded_int(repair_cost_cents, "repair_cost_cents", minimum=0, maximum=10_000_000)
        if repair > 0 and outcome not in ("faulted", "aborted"):
            raise ValidationError(
                "repair costs attach to faulted or aborted moves",
                code="repair_cost_outcome",
            )
        actual: int | None = None
        if actual_duration_seconds is not None:
            actual = bounded_int(
                actual_duration_seconds,
                "actual_duration_seconds",
                minimum=1,
                maximum=3600,
            )
        elif outcome == "completed":
            actual = int(move["duration_seconds"])
        executed = parse_datetime(executed_at, "executed_at")
        if conn.execute(
            "SELECT id FROM automation_executions" " WHERE move_id = ? AND performance_id = ?",
            (move_id, performance_id),
        ).fetchone():
            raise ConflictError(
                f"move #{move_id} is already logged for performance" f" #{performance_id}",
                code="execution_exists",
            )
        cursor = conn.execute(
            "INSERT INTO automation_executions (move_id, performance_id,"
            " operator_id, executed_at, outcome, actual_duration_seconds,"
            " repair_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                move_id,
                performance_id,
                operator["id"],
                format_datetime(executed),
                outcome,
                actual,
                repair,
                note_text,
            ),
        )
        execution_id = int(cursor.lastrowid or 0)
        if outcome == "faulted":
            conn.execute(
                "UPDATE automation_axes SET status = 'maintenance'" " WHERE id = ?",
                (move["axis_id"],),
            )
        audit.record(
            conn,
            actor,
            "automation.execution_log",
            "automation_move",
            move_id,
            {"performance": performance_id, "outcome": outcome},
        )
    return _execution_view(conn, execution_id)


def list_executions(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    move_id: int | None = None,
    outcome: str | None = None,
) -> list[dict[str, Any]]:
    """List the show log, in the order moves ran."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        clauses.append("ae.performance_id = ?")
        params.append(_performance(conn, performance_id)["id"])
    if move_id is not None:
        clauses.append("ae.move_id = ?")
        params.append(_move_view(conn, move_id)["id"])
    if outcome is not None:
        clauses.append("ae.outcome = ?")
        params.append(_choice(outcome, EXECUTION_OUTCOMES, "outcome"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT ae.id FROM automation_executions ae {where}" " ORDER BY ae.executed_at, ae.id",
        params,
    ).fetchall()
    return [_execution_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def readiness_report(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Can the automation plot run this performance? Name blockers."""
    performance = _performance(conn, performance_id)
    show_date = parse_datetime(str(performance["starts_at"]), "starts_at").date()
    moves = list_moves(conn, production_code=str(performance["production_code"]))
    live = [m for m in moves if m["status"] != "cut"]
    approved = [m for m in live if m["status"] == "approved"]
    blockers: list[str] = []
    if not live:
        blockers.append("no automation moves are plotted for this production")
    for move in live:
        if move["status"] != "approved":
            blockers.append(
                f"move #{move['id']} ({move['axis_code']} cue"
                f" {move['cue_label']}) is {move['status']}, not approved"
            )
    expected_start: dict[int, int] = {}
    for move in sorted(approved, key=lambda m: (int(m["axis_id"]), int(m["cue_seconds"]))):
        axis = _axis_view(conn, int(move["axis_id"]))
        label = f"move #{move['id']} ({move['axis_code']} cue {move['cue_label']})"
        if int(move["axis_stage_id"]) != int(performance["stage_id"]):
            blockers.append(f"{label}: axis is fixed to another stage")
        if move["axis_status"] != "active":
            blockers.append(f"{label}: axis is {move['axis_status']}")
        blocker = _inspection_blocker(conn, int(move["axis_id"]), show_date)
        if blocker is not None:
            blockers.append(f"{label}: {blocker}")
        if move["operator_id"] is None:
            blockers.append(f"{label}: no operator assigned")
        elif not _certified_on(conn, int(move["axis_id"]), int(move["operator_id"]), show_date):
            blockers.append(
                f"{label}: operator {move['operator_code']} is not"
                f" certified for {move['axis_code']} on {show_date}"
            )
        axis_id = int(move["axis_id"])
        start = expected_start.get(axis_id, int(axis["home_position"]))
        if int(move["from_position"]) != start:
            blockers.append(
                f"{label}: plot starts at {move['from_position']}"
                f" {move['axis_unit']} but the axis will be at {start}"
            )
        expected_start[axis_id] = int(move["to_position"])
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "ready": not blockers,
        "approved_moves": len(approved),
        "blockers": blockers,
        "moves": approved,
    }


def utilisation_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Moves, travel, faults and machinery money per axis."""
    rows = conn.execute(
        """
        SELECT aa.code AS axis_code, aa.name AS axis_name, aa.kind,
               aa.unit, aa.status,
               (SELECT COUNT(*) FROM automation_moves m
                 WHERE m.axis_id = aa.id AND m.status <> 'cut')
                   AS plotted_moves,
               (SELECT COUNT(*) FROM automation_moves m
                 WHERE m.axis_id = aa.id AND m.status = 'approved')
                   AS approved_moves,
               (SELECT COALESCE(SUM(m.duration_seconds), 0)
                  FROM automation_moves m
                 WHERE m.axis_id = aa.id AND m.status = 'approved')
                   AS planned_seconds,
               (SELECT COUNT(*) FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id) AS executions,
               (SELECT COUNT(*) FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id AND e.outcome = 'completed')
                   AS completed,
               (SELECT COUNT(*) FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id AND e.outcome = 'faulted')
                   AS faulted,
               (SELECT COALESCE(SUM(ABS(m.to_position - m.from_position)), 0)
                  FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id AND e.outcome = 'completed')
                   AS travel_units,
               (SELECT COALESCE(SUM(cost_cents), 0)
                  FROM automation_inspections i
                 WHERE i.axis_id = aa.id) AS inspection_cost_cents,
               (SELECT COALESCE(SUM(e.repair_cost_cents), 0)
                  FROM automation_executions e
                  JOIN automation_moves m ON m.id = e.move_id
                 WHERE m.axis_id = aa.id) AS repair_cost_cents
          FROM automation_axes aa
         ORDER BY aa.code
        """
    ).fetchall()
    report = rows_list(rows)
    for row in report:
        executions = int(row["executions"] or 0)
        row["fault_rate_pct"] = (
            round(100.0 * int(row["faulted"] or 0) / executions, 1) if executions else None
        )
        row["total_cost_cents"] = int(row["inspection_cost_cents"] or 0) + int(
            row["repair_cost_cents"] or 0
        )
    return report


def overdue_inspections_report(conn: sqlite3.Connection, *, on: str) -> list[dict[str, Any]]:
    """Axes that may not run on a date, and why, worst first."""
    day = parse_date(on, "on")
    report: list[dict[str, Any]] = []
    for axis in list_axes(conn):
        if axis["status"] == "retired":
            continue
        blocker = _inspection_blocker(conn, int(axis["id"]), day)
        if blocker is None:
            continue
        latest = _latest_inspection(conn, int(axis["id"]))
        expires = latest["expires_on"] if latest else None
        report.append(
            {
                "axis_code": axis["code"],
                "axis_name": axis["name"],
                "kind": axis["kind"],
                "status": axis["status"],
                "reason": blocker,
                "last_result": latest["result"] if latest else None,
                "last_inspected_on": latest["inspected_on"] if latest else None,
                "expires_on": expires,
                "days_overdue": (
                    (day - parse_date(str(expires), "expires_on")).days if expires else None
                ),
            }
        )
    report.sort(
        key=lambda r: (
            r["days_overdue"] is not None,
            -(int(r["days_overdue"]) if r["days_overdue"] is not None else 0),
            str(r["axis_code"]),
        )
    )
    return report
