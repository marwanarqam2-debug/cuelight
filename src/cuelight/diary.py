"""Stage diary: holds, options and blackouts on stage time.

A stage diary is where a venue's future is negotiated. A **hold**
reserves stage time for a production (or for the house itself:
maintenance, a dark day) and walks ``pencilled -> held -> confirmed``,
or out through ``released`` / ``cancelled`` / ``expired``. Pencilled
and held entries are options -- they may overlap each other and the
diary reports the contention -- but a **confirmed** hold is a promise:
confirming refuses if it overlaps another confirmed hold, a live
performance, or a stage rehearsal belonging to a different
production. The same promise binds the other direction: scheduling a
performance or a stage rehearsal inside a confirmed hold for someone
else (or inside a dark/maintenance blackout) is refused.

Holds carry an option expiry; ``sweep_expired`` releases lapsed
options so the diary does not fill with ghosts, and releasing a
confirmed hold names the waiting options that now have first refusal
on the freed time. Reports merge holds, performances and rehearsals
into one timeline per stage, list every clash among live options,
and summarise confirmed hours by kind against the period.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, productions, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

HOLD_KINDS = (
    "fit_up",
    "tech",
    "dress",
    "performance_block",
    "rehearsal_block",
    "maintenance",
    "dark",
    "hire_block",
    "other",
)
HOLD_STATUSES = ("pencilled", "held", "confirmed", "released", "cancelled", "expired")
LIVE_STATUSES = ("pencilled", "held", "confirmed")
OPTION_STATUSES = ("pencilled", "held")
# House kinds need no production and block everybody.
HOUSE_KINDS = ("maintenance", "dark")
HOLD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "pencilled": ("held", "confirmed", "released", "cancelled"),
    "held": ("confirmed", "released", "cancelled"),
    "confirmed": ("released", "cancelled"),
    "released": (),
    "cancelled": (),
    "expired": (),
}
DEFAULT_RUNTIME_MINUTES = 120
INTERVAL_MINUTES = 20


def _span(starts_at: str, ends_at: str) -> tuple[datetime, datetime]:
    start = parse_datetime(starts_at, "starts_at")
    end = parse_datetime(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("ends_at must be after starts_at", code="bad_time_range")
    if end - start > timedelta(days=366):
        raise ValidationError("a hold may span at most a year", code="bad_time_range")
    return start, end


def _overlaps(a_start: str, a_end: str, b_start: str, b_end: str) -> bool:
    return a_start < b_end and b_start < a_end


def _performance_end(starts_at: str, runtime_minutes: int, intervals: int) -> str:
    runtime = runtime_minutes or DEFAULT_RUNTIME_MINUTES
    minutes = runtime + intervals * INTERVAL_MINUTES
    return format_datetime(parse_datetime(starts_at) + timedelta(minutes=minutes))


# --------------------------------------------------------------------- holds


def _hold_view(conn: sqlite3.Connection, hold_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT h.*, st.code AS stage_code, v.code AS venue_code,
               pr.code AS production_code, pr.title AS production_title
          FROM diary_holds h
          JOIN stages st ON st.id = h.stage_id
          JOIN venues v ON v.id = st.venue_id
          LEFT JOIN productions pr ON pr.id = h.production_id
         WHERE h.id = ?
        """,
        (hold_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"diary hold #{hold_id} does not exist", code="hold_not_found")
    start = parse_datetime(str(view["starts_at"]))
    end = parse_datetime(str(view["ends_at"]))
    view["hours"] = round((end - start).total_seconds() / 3600, 2)
    return view


def get_hold(conn: sqlite3.Connection, hold_id: int) -> dict[str, Any]:
    """Fetch one diary hold."""
    return _hold_view(conn, hold_id)


def _live_holds(
    conn: sqlite3.Connection, stage_id: int, starts_at: str, ends_at: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT h.*, pr.code AS production_code FROM diary_holds h
          LEFT JOIN productions pr ON pr.id = h.production_id
         WHERE h.stage_id = ?
           AND h.status IN ('pencilled', 'held', 'confirmed')
           AND h.starts_at < ? AND h.ends_at > ?
         ORDER BY h.starts_at, h.id
        """,
        (stage_id, ends_at, starts_at),
    ).fetchall()
    return rows_list(rows)


def _stage_performances(
    conn: sqlite3.Connection, stage_id: int, starts_at: str, ends_at: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT pf.id, pf.production_id, pf.starts_at, pf.kind, pf.status,
               pr.code AS production_code, pr.runtime_minutes, pr.intervals
          FROM performances pf
          JOIN productions pr ON pr.id = pf.production_id
         WHERE pf.stage_id = ?
           AND pf.status NOT IN ('cancelled', 'postponed')
           AND pf.starts_at < ?
         ORDER BY pf.starts_at
        """,
        (stage_id, ends_at),
    ).fetchall()
    result = []
    for row in rows_list(rows):
        row["ends_at"] = _performance_end(
            str(row["starts_at"]), int(row["runtime_minutes"]), int(row["intervals"])
        )
        if _overlaps(starts_at, ends_at, str(row["starts_at"]), str(row["ends_at"])):
            result.append(row)
    return result


def _stage_rehearsals(
    conn: sqlite3.Connection, stage_id: int, starts_at: str, ends_at: str
) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT h.id, h.production_id, h.starts_at, h.ends_at, h.kind,
               pr.code AS production_code
          FROM rehearsals h
          JOIN productions pr ON pr.id = h.production_id
         WHERE h.stage_id = ? AND h.status != 'cancelled'
           AND h.starts_at < ? AND h.ends_at > ?
         ORDER BY h.starts_at
        """,
        (stage_id, ends_at, starts_at),
    ).fetchall()
    return rows_list(rows)


def hold_clashes(conn: sqlite3.Connection, hold: dict[str, Any]) -> list[dict[str, Any]]:
    """Everything a hold's confirmation would collide with.

    Confirmed holds, live performances and stage rehearsals of a
    different production (or any production, for house kinds) count;
    the hold's own production's performances and rehearsals are the
    point of the hold, not a clash.
    """
    clashes: list[dict[str, Any]] = []
    starts_at, ends_at = str(hold["starts_at"]), str(hold["ends_at"])
    for other in _live_holds(conn, int(hold["stage_id"]), starts_at, ends_at):
        if other["id"] == hold["id"] or other["status"] != "confirmed":
            continue
        if hold["production_id"] is not None and other["production_id"] == hold["production_id"]:
            continue
        clashes.append(
            {
                "type": "hold",
                "id": other["id"],
                "kind": other["kind"],
                "production_code": other["production_code"],
                "starts_at": other["starts_at"],
                "ends_at": other["ends_at"],
            }
        )
    for performance in _stage_performances(conn, int(hold["stage_id"]), starts_at, ends_at):
        if (
            hold["production_id"] is not None
            and performance["production_id"] == hold["production_id"]
        ):
            continue
        clashes.append(
            {
                "type": "performance",
                "id": performance["id"],
                "kind": performance["kind"],
                "production_code": performance["production_code"],
                "starts_at": performance["starts_at"],
                "ends_at": performance["ends_at"],
            }
        )
    for rehearsal in _stage_rehearsals(conn, int(hold["stage_id"]), starts_at, ends_at):
        if (
            hold["production_id"] is not None
            and rehearsal["production_id"] == hold["production_id"]
        ):
            continue
        clashes.append(
            {
                "type": "rehearsal",
                "id": rehearsal["id"],
                "kind": rehearsal["kind"],
                "production_code": rehearsal["production_code"],
                "starts_at": rehearsal["starts_at"],
                "ends_at": rehearsal["ends_at"],
            }
        )
    return clashes


def add_hold(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    kind: str,
    starts_at: str,
    ends_at: str,
    production_code: str | None = None,
    title: str = "",
    status: str = "pencilled",
    option_rank: int = 1,
    expires_at: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Pencil, hold or (if the diary is clear) confirm stage time."""
    with mutate(conn):
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] != "active":
            raise StateError(f"stage {stage['code']} is {stage['status']}", code="stage_not_active")
        kind = _choice(kind, HOLD_KINDS, "kind")
        status = _choice(status, ("pencilled", "held", "confirmed"), "status")
        start, end = _span(starts_at, ends_at)
        option_rank = bounded_int(option_rank, "option_rank", minimum=1, maximum=99)
        production_id = None
        if kind in HOUSE_KINDS:
            if production_code is not None:
                raise ValidationError(
                    f"a {kind} hold belongs to the house, not a production",
                    code="house_hold_production",
                )
        else:
            if production_code is None:
                raise ValidationError(
                    f"a {kind} hold needs a production", code="production_required"
                )
            production = productions.get_production(conn, production_code)
            if production["status"] in productions.FROZEN:
                raise StateError(
                    f"production {production['code']} is {production['status']}",
                    code="production_frozen",
                )
            production_id = int(production["id"])
        expires = None
        if expires_at is not None:
            if status == "confirmed":
                raise ValidationError("a confirmed hold has no option expiry", code="bad_expiry")
            expires_dt = parse_datetime(expires_at, "expires_at")
            if expires_dt >= end:
                raise ValidationError(
                    "an option must expire before the held time ends", code="bad_expiry"
                )
            expires = format_datetime(expires_dt)
        cursor = conn.execute(
            "INSERT INTO diary_holds (stage_id, production_id, kind, title,"
            " starts_at, ends_at, status, option_rank, expires_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stage["id"],
                production_id,
                kind,
                clean_text(title, "title", max_length=200, allow_empty=True),
                format_datetime(start),
                format_datetime(end),
                status,
                option_rank,
                expires,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        hold_id = int(cursor.lastrowid or 0)
        if status == "confirmed":
            clashes = hold_clashes(conn, _hold_view(conn, hold_id))
            if clashes:
                first = clashes[0]
                raise ConflictError(
                    f"stage {stage['code']} is already promised:"
                    f" {first['type']} #{first['id']}"
                    f" ({first['production_code'] or 'house'})"
                    f" {first['starts_at']}..{first['ends_at']}",
                    code="diary_clash",
                )
        audit.record(
            conn,
            actor,
            "diary.hold_add",
            "diary_hold",
            hold_id,
            {"kind": kind, "status": status, "stage": stage["code"]},
        )
    return _hold_view(conn, hold_id)


def set_hold_status(
    conn: sqlite3.Connection, actor: str, hold_id: int, *, status: str
) -> dict[str, Any]:
    """Advance, release or cancel a hold.

    Confirming re-checks the diary; releasing a confirmed hold names
    the waiting options with first refusal on the freed time.
    """
    status = _choice(status, HOLD_STATUSES, "status")
    with mutate(conn):
        hold = _hold_view(conn, hold_id)
        if status not in HOLD_TRANSITIONS[str(hold["status"])]:
            raise StateError(
                f"hold #{hold_id} is {hold['status']}; it cannot become {status}",
                code="bad_transition",
            )
        if status == "confirmed":
            clashes = hold_clashes(conn, hold)
            if clashes:
                first = clashes[0]
                raise ConflictError(
                    f"hold #{hold_id} clashes with {first['type']} #{first['id']}"
                    f" ({first['production_code'] or 'house'})"
                    f" {first['starts_at']}..{first['ends_at']}",
                    code="diary_clash",
                )
        waiting: list[dict[str, Any]] = []
        if status in ("released", "cancelled") and hold["status"] == "confirmed":
            waiting = [
                other
                for other in _live_holds(
                    conn, int(hold["stage_id"]), str(hold["starts_at"]), str(hold["ends_at"])
                )
                if other["id"] != hold_id and other["status"] in OPTION_STATUSES
            ]
            waiting.sort(key=lambda other: (int(other["option_rank"]), int(other["id"])))
        conn.execute("UPDATE diary_holds SET status = ? WHERE id = ?", (status, hold_id))
        audit.record(conn, actor, "diary.hold_status", "diary_hold", hold_id, {"status": status})
    result = _hold_view(conn, hold_id)
    result["first_refusal"] = [
        {
            "id": other["id"],
            "kind": other["kind"],
            "production_code": other["production_code"],
            "option_rank": other["option_rank"],
            "starts_at": other["starts_at"],
            "ends_at": other["ends_at"],
        }
        for other in waiting
    ]
    return result


def sweep_expired(conn: sqlite3.Connection, actor: str, *, as_of: str) -> list[dict[str, Any]]:
    """Expire pencilled/held options whose option expiry has passed."""
    moment = format_datetime(parse_datetime(as_of, "as_of"))
    with mutate(conn):
        rows = conn.execute(
            "SELECT id FROM diary_holds"
            " WHERE status IN ('pencilled', 'held')"
            "   AND expires_at IS NOT NULL AND expires_at <= ?"
            " ORDER BY expires_at, id",
            (moment,),
        ).fetchall()
        expired = []
        for row in rows:
            hold_id = int(row["id"])
            conn.execute("UPDATE diary_holds SET status = 'expired' WHERE id = ?", (hold_id,))
            audit.record(conn, actor, "diary.hold_expire", "diary_hold", hold_id, {})
            expired.append(hold_id)
    return [_hold_view(conn, hold_id) for hold_id in expired]


def list_holds(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    stage_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List holds in diary order."""
    clauses: list[str] = []
    params: list[Any] = []
    if stage_code is not None:
        if venue_code is None:
            raise ValidationError("a venue is required to locate the stage", code="venue_required")
        clauses.append("h.stage_id = ?")
        params.append(venues.get_stage(conn, venue_code, stage_code)["id"])
    elif venue_code is not None:
        clauses.append("st.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if production_code is not None:
        clauses.append("h.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(_choice(status, HOLD_STATUSES, "status"))
    if since is not None:
        clauses.append("h.ends_at > ?")
        params.append(format_datetime(parse_datetime(since, "since")))
    if until is not None:
        clauses.append("h.starts_at < ?")
        params.append(format_datetime(parse_datetime(until, "until")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT h.id FROM diary_holds h
          JOIN stages st ON st.id = h.stage_id {where}
         ORDER BY h.starts_at, h.option_rank, h.id
        """,
        params,
    ).fetchall()
    return [_hold_view(conn, int(row["id"])) for row in rows]


def check_stage_free(
    conn: sqlite3.Connection,
    *,
    stage_id: int,
    stage_code: str,
    production_id: int,
    start: datetime,
    end: datetime,
) -> None:
    """Refuse stage use inside another production's confirmed hold.

    Called by performance and rehearsal scheduling so the diary's
    promises bind in both directions; dark and maintenance blackouts
    block every production.
    """
    starts_at, ends_at = format_datetime(start), format_datetime(end)
    for hold in _live_holds(conn, stage_id, starts_at, ends_at):
        if hold["status"] != "confirmed":
            continue
        if hold["production_id"] is not None and int(hold["production_id"]) == production_id:
            continue
        raise ConflictError(
            f"stage {stage_code} is held ({hold['kind']})"
            f" for {hold['production_code'] or 'the house'}"
            f" {hold['starts_at']}..{hold['ends_at']}",
            code="diary_hold",
        )


# ------------------------------------------------------------------ reports


def timeline(
    conn: sqlite3.Connection,
    venue_code: str,
    stage_code: str,
    *,
    since: str,
    until: str,
) -> dict[str, Any]:
    """One merged diary: holds, performances and rehearsals."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    start, end = _span(since, until)
    since_text, until_text = format_datetime(start), format_datetime(end)
    entries: list[dict[str, Any]] = []
    for hold in _live_holds(conn, int(stage["id"]), since_text, until_text):
        entries.append(
            {
                "type": "hold",
                "id": hold["id"],
                "kind": hold["kind"],
                "status": hold["status"],
                "production_code": hold["production_code"],
                "title": hold["title"],
                "starts_at": hold["starts_at"],
                "ends_at": hold["ends_at"],
            }
        )
    for performance in _stage_performances(conn, int(stage["id"]), since_text, until_text):
        entries.append(
            {
                "type": "performance",
                "id": performance["id"],
                "kind": performance["kind"],
                "status": performance["status"],
                "production_code": performance["production_code"],
                "title": "",
                "starts_at": performance["starts_at"],
                "ends_at": performance["ends_at"],
            }
        )
    for rehearsal in _stage_rehearsals(conn, int(stage["id"]), since_text, until_text):
        entries.append(
            {
                "type": "rehearsal",
                "id": rehearsal["id"],
                "kind": rehearsal["kind"],
                "status": "scheduled",
                "production_code": rehearsal["production_code"],
                "title": "",
                "starts_at": rehearsal["starts_at"],
                "ends_at": rehearsal["ends_at"],
            }
        )
    entries.sort(key=lambda entry: (str(entry["starts_at"]), str(entry["type"])))
    return {
        "venue_code": stage["venue_code"],
        "stage_code": stage["code"],
        "since": since_text,
        "until": until_text,
        "entries": entries,
    }


def contention(conn: sqlite3.Connection, *, venue_code: str | None = None) -> list[dict[str, Any]]:
    """Live options that overlap a confirmed promise or each other."""
    holds = [
        hold for hold in list_holds(conn, venue_code=venue_code) if hold["status"] in LIVE_STATUSES
    ]
    result = []
    for hold in holds:
        clashes = hold_clashes(conn, hold)
        rivals = [
            other
            for other in holds
            if other["id"] != hold["id"]
            and other["stage_id"] == hold["stage_id"]
            and other["status"] in OPTION_STATUSES
            and hold["status"] in OPTION_STATUSES
            and other["production_id"] != hold["production_id"]
            and _overlaps(
                str(hold["starts_at"]),
                str(hold["ends_at"]),
                str(other["starts_at"]),
                str(other["ends_at"]),
            )
        ]
        if clashes or rivals:
            result.append(
                {
                    "hold_id": hold["id"],
                    "stage_code": hold["stage_code"],
                    "venue_code": hold["venue_code"],
                    "kind": hold["kind"],
                    "status": hold["status"],
                    "production_code": hold["production_code"],
                    "starts_at": hold["starts_at"],
                    "ends_at": hold["ends_at"],
                    "clashes": clashes,
                    "rival_options": [int(other["id"]) for other in rivals],
                }
            )
    return result


def utilisation(
    conn: sqlite3.Connection, venue_code: str, stage_code: str, *, since: str, until: str
) -> dict[str, Any]:
    """Confirmed diary hours by kind against the period."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    start, end = _span(since, until)
    since_text, until_text = format_datetime(start), format_datetime(end)
    period_hours = (end - start).total_seconds() / 3600
    by_kind: dict[str, float] = {}
    confirmed = 0
    for hold in _live_holds(conn, int(stage["id"]), since_text, until_text):
        if hold["status"] != "confirmed":
            continue
        confirmed += 1
        first = max(str(hold["starts_at"]), since_text)
        last = min(str(hold["ends_at"]), until_text)
        hours = (parse_datetime(last) - parse_datetime(first)).total_seconds() / 3600
        by_kind[str(hold["kind"])] = round(by_kind.get(str(hold["kind"]), 0.0) + hours, 2)
    booked = round(sum(by_kind.values()), 2)
    performances = _stage_performances(conn, int(stage["id"]), since_text, until_text)
    return {
        "venue_code": stage["venue_code"],
        "stage_code": stage["code"],
        "since": since_text,
        "until": until_text,
        "period_hours": round(period_hours, 2),
        "confirmed_holds": confirmed,
        "booked_hours": booked,
        "booked_pct": round(booked * 100.0 / period_hours, 1) if period_hours else 0.0,
        "by_kind": by_kind,
        "performances": len(performances),
    }
