"""Seasons, productions, scripts (acts/scenes) and roles.

A production moves through a fixed lifecycle::

    proposed -> approved -> casting -> rehearsing -> tech -> previews
             -> running -> closed          (cancelled from any live state)

Rules enforced here:

* Season and production date ranges must be sane; a production assigned
  to a season must open and close inside that season when dates are set.
* A production can only be placed on an active stage of an open venue,
  and only before it starts running (the house is fixed once selling).
* Acts and scenes are numbered uniquely; scene minute estimates roll up
  into a script runtime that can be compared with the advertised runtime.
* Roles (characters) belong to a production, can be cut but never
  deleted, and carry casting requirements used by the casting module.
* Closed or cancelled productions are frozen: no script or role edits.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

SEASON_STATUSES = ("planning", "announced", "active", "closed")
PRODUCTION_STATUSES = (
    "proposed",
    "approved",
    "casting",
    "rehearsing",
    "tech",
    "previews",
    "running",
    "closed",
    "cancelled",
)
TRANSITIONS: dict[str, tuple[str, ...]] = {
    "proposed": ("approved", "cancelled"),
    "approved": ("casting", "cancelled"),
    "casting": ("rehearsing", "cancelled"),
    "rehearsing": ("tech", "cancelled"),
    "tech": ("previews", "rehearsing", "cancelled"),
    "previews": ("running", "tech", "cancelled"),
    "running": ("closed",),
    "closed": (),
    "cancelled": (),
}
FROZEN = ("closed", "cancelled")


# ---------------------------------------------------------------- seasons


def get_season(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a season by code."""
    row = conn.execute(
        "SELECT * FROM seasons WHERE code = ?", (clean_code(code, "season code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"season {code} not found", code="season_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def add_season(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    starts_on: str,
    ends_on: str,
) -> dict[str, Any]:
    """Create a season; overlapping seasons are allowed (festivals etc.)."""
    season_code = clean_code(code, "season code")
    start = parse_date(starts_on, "starts_on")
    end = parse_date(ends_on, "ends_on")
    if end < start:
        raise ValidationError("season ends_on is before starts_on", code="bad_date_range")
    with mutate(conn):
        if conn.execute("SELECT id FROM seasons WHERE code = ?", (season_code,)).fetchone():
            raise ConflictError(f"season {season_code} already exists", code="season_exists")
        cursor = conn.execute(
            "INSERT INTO seasons (code, name, starts_on, ends_on) VALUES (?, ?, ?, ?)",
            (season_code, clean_text(name, "name"), start.isoformat(), end.isoformat()),
        )
        audit.record(
            conn, actor, "season.add", "season", int(cursor.lastrowid or 0), {"code": season_code}
        )
    return get_season(conn, season_code)


def set_season_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Advance a season; a closed season stays closed, and a season with
    live productions cannot close."""
    _choice(status, SEASON_STATUSES, "status")
    with mutate(conn):
        season = get_season(conn, code)
        order = SEASON_STATUSES
        if order.index(status) <= order.index(str(season["status"])):
            raise StateError(
                f"season {season['code']} cannot move from {season['status']} to {status}",
                code="bad_transition",
            )
        if status == "closed":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM productions WHERE season_id = ?"
                " AND status NOT IN ('closed', 'cancelled')",
                (season["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"season {season['code']} still has {live} live production(s)",
                    code="season_has_live_productions",
                )
        conn.execute("UPDATE seasons SET status = ? WHERE id = ?", (status, season["id"]))
        audit.record(
            conn,
            actor,
            "season.status",
            "season",
            int(season["id"]),
            {"from": season["status"], "to": status},
        )
    return get_season(conn, code)


def list_seasons(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List seasons with production counts."""
    rows = conn.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM productions p WHERE p.season_id = s.id)"
        " AS productions FROM seasons s ORDER BY s.starts_on, s.code"
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------ productions


def get_production(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a production by code, with season/stage codes resolved."""
    row = conn.execute(
        """
        SELECT p.*, s.code AS season_code, st.code AS stage_code,
               v.code AS venue_code
          FROM productions p
          LEFT JOIN seasons s ON s.id = p.season_id
          LEFT JOIN stages st ON st.id = p.stage_id
          LEFT JOIN venues v ON v.id = st.venue_id
         WHERE p.code = ?
        """,
        (clean_code(code, "production code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"production {code} not found", code="production_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def _check_dates_within_season(
    season: dict[str, Any] | None, opens_on: str | None, closes_on: str | None
) -> None:
    if season is None:
        return
    for field, value in (("opens_on", opens_on), ("closes_on", closes_on)):
        if value is not None and not (season["starts_on"] <= value <= season["ends_on"]):
            raise ValidationError(
                f"{field} {value} is outside season {season['code']} "
                f"({season['starts_on']} to {season['ends_on']})",
                code="outside_season",
            )


def add_production(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    season_code: str | None = None,
    genre: str = "",
    synopsis: str = "",
    runtime_minutes: int = 0,
    intervals: int = 0,
    age_guidance: str = "",
    opens_on: str | None = None,
    closes_on: str | None = None,
) -> dict[str, Any]:
    """Propose a new production, optionally inside a season."""
    production_code = clean_code(code, "production code")
    bounded_int(runtime_minutes, "runtime_minutes", minimum=0, maximum=24 * 60)
    bounded_int(intervals, "intervals", minimum=0, maximum=5)
    opens = parse_date(opens_on, "opens_on").isoformat() if opens_on else None
    closes = parse_date(closes_on, "closes_on").isoformat() if closes_on else None
    if opens and closes and closes < opens:
        raise ValidationError("closes_on is before opens_on", code="bad_date_range")
    with mutate(conn):
        season = get_season(conn, season_code) if season_code else None
        if season is not None and season["status"] == "closed":
            raise StateError(f"season {season['code']} is closed", code="season_closed")
        _check_dates_within_season(season, opens, closes)
        if conn.execute("SELECT id FROM productions WHERE code = ?", (production_code,)).fetchone():
            raise ConflictError(
                f"production {production_code} already exists", code="production_exists"
            )
        cursor = conn.execute(
            "INSERT INTO productions (code, title, season_id, genre, synopsis,"
            " runtime_minutes, intervals, age_guidance, opens_on, closes_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production_code,
                clean_text(title, "title"),
                season["id"] if season else None,
                clean_text(genre, "genre", max_length=80, allow_empty=True),
                clean_text(synopsis, "synopsis", max_length=2000, allow_empty=True),
                runtime_minutes,
                intervals,
                clean_text(age_guidance, "age_guidance", max_length=40, allow_empty=True),
                opens,
                closes,
            ),
        )
        audit.record(
            conn,
            actor,
            "production.add",
            "production",
            int(cursor.lastrowid or 0),
            {"code": production_code},
        )
    return get_production(conn, production_code)


def assign_stage(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    venue_code: str,
    stage_code: str,
) -> dict[str, Any]:
    """Place a production on a stage (before it starts running)."""
    with mutate(conn):
        production = get_production(conn, production_code)
        if production["status"] in FROZEN or production["status"] == "running":
            raise StateError(
                f"production {production['code']} is {production['status']}; "
                "its stage can no longer change",
                code="production_frozen",
            )
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] != "open":
            raise StateError(f"venue {venue['code']} is {venue['status']}", code="venue_not_open")
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] != "active":
            raise StateError(f"stage {stage['code']} is {stage['status']}", code="stage_not_active")
        conn.execute(
            "UPDATE productions SET stage_id = ? WHERE id = ?",
            (stage["id"], production["id"]),
        )
        audit.record(
            conn,
            actor,
            "production.assign_stage",
            "production",
            int(production["id"]),
            {"venue": venue["code"], "stage": stage["code"]},
        )
    return get_production(conn, production_code)


def set_production_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a production through its lifecycle state machine.

    Entering ``casting`` requires at least one active role; entering
    ``previews`` or ``running`` requires an assigned stage, so a show
    cannot open nowhere.
    """
    _choice(status, PRODUCTION_STATUSES, "status")
    with mutate(conn):
        production = get_production(conn, code)
        allowed = TRANSITIONS[str(production["status"])]
        if status not in allowed:
            raise StateError(
                f"production {production['code']} cannot move from "
                f"{production['status']} to {status}"
                + (f" (allowed: {', '.join(allowed)})" if allowed else " (terminal)"),
                code="bad_transition",
            )
        if status == "casting":
            roles = conn.execute(
                "SELECT COUNT(*) AS n FROM roles WHERE production_id = ? AND status = 'active'",
                (production["id"],),
            ).fetchone()["n"]
            if not roles:
                raise StateError("add at least one role before casting", code="no_roles")
        if status in ("previews", "running") and production["stage_id"] is None:
            raise StateError("assign a stage before previews", code="no_stage")
        conn.execute("UPDATE productions SET status = ? WHERE id = ?", (status, production["id"]))
        audit.record(
            conn,
            actor,
            "production.status",
            "production",
            int(production["id"]),
            {"from": production["status"], "to": status},
        )
    return get_production(conn, code)


def list_productions(
    conn: sqlite3.Connection,
    *,
    season_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List productions, optionally filtered by season or status."""
    if status is not None:
        _choice(status, PRODUCTION_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if season_code is not None:
        clauses.append("p.season_id = ?")
        params.append(get_season(conn, season_code)["id"])
    if status is not None:
        clauses.append("p.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT p.*, s.code AS season_code, st.code AS stage_code,
               (SELECT COUNT(*) FROM roles r WHERE r.production_id = p.id
                  AND r.status = 'active') AS roles
          FROM productions p
          LEFT JOIN seasons s ON s.id = p.season_id
          LEFT JOIN stages st ON st.id = p.stage_id
          {where}
         ORDER BY p.opens_on IS NULL, p.opens_on, p.code
        """,
        params,
    ).fetchall()
    return rows_list(rows)


def _require_editable(production: dict[str, Any]) -> None:
    if production["status"] in FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']} and frozen",
            code="production_frozen",
        )


# ----------------------------------------------------------------- script


def add_act(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    act_number: int,
    title: str = "",
) -> dict[str, Any]:
    """Add an act to a production's script."""
    bounded_int(act_number, "act_number", minimum=1, maximum=20)
    with mutate(conn):
        production = get_production(conn, production_code)
        _require_editable(production)
        if conn.execute(
            "SELECT id FROM acts WHERE production_id = ? AND act_number = ?",
            (production["id"], act_number),
        ).fetchone():
            raise ConflictError(
                f"act {act_number} already exists in {production['code']}",
                code="act_exists",
            )
        cursor = conn.execute(
            "INSERT INTO acts (production_id, act_number, title) VALUES (?, ?, ?)",
            (production["id"], act_number, clean_text(title, "title", allow_empty=True)),
        )
        audit.record(
            conn, actor, "act.add", "production", int(production["id"]), {"act": act_number}
        )
        act_id = int(cursor.lastrowid or 0)
    return {
        "id": act_id,
        "production_code": production["code"],
        "act_number": act_number,
        "title": title,
    }


def add_scene(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    act_number: int,
    scene_number: int,
    *,
    title: str = "",
    location: str = "",
    synopsis: str = "",
    pages: int = 0,
    est_minutes: int = 0,
) -> dict[str, Any]:
    """Add a scene to an act, with page and minute estimates."""
    bounded_int(scene_number, "scene_number", minimum=1, maximum=200)
    bounded_int(pages, "pages", minimum=0, maximum=2000)
    bounded_int(est_minutes, "est_minutes", minimum=0, maximum=24 * 60)
    with mutate(conn):
        production = get_production(conn, production_code)
        _require_editable(production)
        act = conn.execute(
            "SELECT * FROM acts WHERE production_id = ? AND act_number = ?",
            (production["id"], act_number),
        ).fetchone()
        if act is None:
            raise NotFoundError(
                f"act {act_number} not found in {production['code']}", code="act_not_found"
            )
        if conn.execute(
            "SELECT id FROM scenes WHERE act_id = ? AND scene_number = ?",
            (act["id"], scene_number),
        ).fetchone():
            raise ConflictError(
                f"scene {act_number}.{scene_number} already exists", code="scene_exists"
            )
        cursor = conn.execute(
            "INSERT INTO scenes (act_id, scene_number, title, location, synopsis,"
            " pages, est_minutes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                act["id"],
                scene_number,
                clean_text(title, "title", allow_empty=True),
                clean_text(location, "location", allow_empty=True),
                clean_text(synopsis, "synopsis", max_length=2000, allow_empty=True),
                pages,
                est_minutes,
            ),
        )
        audit.record(
            conn,
            actor,
            "scene.add",
            "production",
            int(production["id"]),
            {"act": act_number, "scene": scene_number},
        )
        scene_id = int(cursor.lastrowid or 0)
    return {
        "id": scene_id,
        "production_code": production["code"],
        "act_number": act_number,
        "scene_number": scene_number,
        "title": title,
        "location": location,
        "pages": pages,
        "est_minutes": est_minutes,
    }


def script_breakdown(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Return acts/scenes with page and minute roll-ups vs advertised runtime."""
    production = get_production(conn, production_code)
    acts = rows_list(
        conn.execute(
            "SELECT * FROM acts WHERE production_id = ? ORDER BY act_number",
            (production["id"],),
        ).fetchall()
    )
    total_pages = 0
    total_minutes = 0
    for act in acts:
        scenes = rows_list(
            conn.execute(
                "SELECT * FROM scenes WHERE act_id = ? ORDER BY scene_number",
                (act["id"],),
            ).fetchall()
        )
        act["scenes"] = scenes
        act["pages"] = sum(int(s["pages"]) for s in scenes)
        act["est_minutes"] = sum(int(s["est_minutes"]) for s in scenes)
        total_pages += int(act["pages"])
        total_minutes += int(act["est_minutes"])
    return {
        "production_code": production["code"],
        "title": production["title"],
        "acts": acts,
        "total_pages": total_pages,
        "script_minutes": total_minutes,
        "advertised_runtime_minutes": production["runtime_minutes"],
        "intervals": production["intervals"],
    }


# ------------------------------------------------------------------ roles


def add_role(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    name: str,
    description: str = "",
    age_min: int | None = None,
    age_max: int | None = None,
    requires_singing: bool = False,
    requires_dancing: bool = False,
    is_ensemble: bool = False,
    understudy_required: bool = False,
) -> dict[str, Any]:
    """Add a character/role to a production."""
    with mutate(conn):
        production = get_production(conn, production_code)
        _require_editable(production)
        role_code = clean_code(code, "role code")
        for field, value in (("age_min", age_min), ("age_max", age_max)):
            if value is not None:
                bounded_int(value, field, minimum=0, maximum=120)
        if age_min is not None and age_max is not None and age_max < age_min:
            raise ValidationError("age_max is below age_min", code="bad_age_range")
        if conn.execute(
            "SELECT id FROM roles WHERE production_id = ? AND code = ?",
            (production["id"], role_code),
        ).fetchone():
            raise ConflictError(
                f"role {role_code} already exists in {production['code']}",
                code="role_exists",
            )
        cursor = conn.execute(
            "INSERT INTO roles (production_id, code, name, description, age_min,"
            " age_max, requires_singing, requires_dancing, is_ensemble,"
            " understudy_required) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                role_code,
                clean_text(name, "name"),
                clean_text(description, "description", max_length=1000, allow_empty=True),
                age_min,
                age_max,
                int(requires_singing),
                int(requires_dancing),
                int(is_ensemble),
                int(understudy_required),
            ),
        )
        audit.record(
            conn,
            actor,
            "role.add",
            "role",
            int(cursor.lastrowid or 0),
            {"production": production["code"], "code": role_code},
        )
    return get_role(conn, production_code, role_code)


def get_role(conn: sqlite3.Connection, production_code: str, role_code: str) -> dict[str, Any]:
    """Fetch one role of a production."""
    production = get_production(conn, production_code)
    row = conn.execute(
        "SELECT * FROM roles WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(role_code, "role code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"role {role_code} not found in {production['code']}", code="role_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    result["production_code"] = production["code"]
    return result


def cut_role(
    conn: sqlite3.Connection, actor: str, production_code: str, role_code: str
) -> dict[str, Any]:
    """Cut a role from the production (kept for history, never deleted)."""
    with mutate(conn):
        production = get_production(conn, production_code)
        _require_editable(production)
        role = get_role(conn, production_code, role_code)
        if role["status"] == "cut":
            raise StateError(f"role {role['code']} is already cut", code="no_change")
        conn.execute("UPDATE roles SET status = 'cut' WHERE id = ?", (role["id"],))
        audit.record(
            conn,
            actor,
            "role.cut",
            "role",
            int(role["id"]),
            {"production": production["code"], "code": role["code"]},
        )
    return get_role(conn, production_code, role_code)


def list_roles(
    conn: sqlite3.Connection, production_code: str, *, include_cut: bool = False
) -> list[dict[str, Any]]:
    """List a production's roles."""
    production = get_production(conn, production_code)
    query = "SELECT * FROM roles WHERE production_id = ?"
    if not include_cut:
        query += " AND status = 'active'"
    query += " ORDER BY is_ensemble, code"
    return rows_list(conn.execute(query, (production["id"],)).fetchall())
