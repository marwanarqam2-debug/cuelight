"""Cue sheets: department cue lists, numbering, and show execution.

Stage management calls a show from cue sheets. Each production keeps
one or more cue lists per department (lighting, sound, fly, stage,
video, automation, pyro); a list is a named, revisable document::

    draft -> locked -> archived
      ^        |
      +--------+   (unlock, only before the production is running)

Rules enforced here:

* Cue numbers are decimal with one fractional digit (``12``, ``12.5``)
  so a cue can be inserted between neighbours without renumbering the
  sheet; internally they are integer tenths. A number is unique among
  the *active* cues of a list -- cutting a cue frees its number.
* A locked list is frozen: no adds, cuts or renumbering. Locking is
  only meaningful once the production reaches tech, and unlocking is
  refused once the production is running (the called show must match
  the sheet the operators rehearsed).
* Triggers: ``manual`` (called "GO"), ``auto_follow`` (fires a fixed
  number of seconds after the previous cue, so it cannot be the first
  cue of a list) and ``timecode`` (fires at an ``HH:MM:SS:FF`` mark;
  timecode cues must run in increasing order down the sheet).
* Every cue carries a standby warning (``warn_seconds`` before GO) and
  a fade time. The sheet view computes the standby sequence, numbering
  gaps, unanchored cues (no act/scene), and the longest auto-follow
  chain, which is the longest stretch the show runs uncalled.
* Executions record what actually happened at a performance -- go,
  late, missed or held -- one row per cue per performance, and roll
  up into a calling-accuracy report per performance and per list.
"""

from __future__ import annotations

import re
import sqlite3
from typing import Any

from cuelight import audit, boxoffice, productions
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_text, format_datetime, parse_datetime
from cuelight.validation import choice as _choice

DEPARTMENTS = ("lighting", "sound", "fly", "stage", "video", "automation", "pyro")
LIST_STATUSES = ("draft", "locked", "archived")
TRIGGERS = ("manual", "auto_follow", "timecode")
RESULTS = ("go", "late", "missed", "held")
LOCKABLE_FROM = ("tech", "previews", "running")
_NUMBER_RE = re.compile(r"^(\d{1,4})(?:\.(\d))?$")
_TIMECODE_RE = re.compile(r"^(\d{2}):([0-5]\d):([0-5]\d):([0-2]\d)$")


def parse_cue_number(value: str) -> int:
    """Parse a cue number like ``12`` or ``12.5`` into integer tenths."""
    match = _NUMBER_RE.match(value.strip())
    if match is None:
        raise ValidationError(
            "cue number must be a whole number with at most one decimal, e.g. 12.5",
            code="bad_cue_number",
        )
    tenths = int(match.group(1)) * 10 + int(match.group(2) or 0)
    if tenths < 1:
        raise ValidationError("cue number must be at least 0.1", code="bad_cue_number")
    return tenths


def format_cue_number(tenths: int) -> str:
    """Render integer tenths back as a cue number (``125`` -> ``12.5``)."""
    whole, frac = divmod(tenths, 10)
    return f"{whole}.{frac}" if frac else str(whole)


def _timecode_frames(value: str) -> int:
    match = _TIMECODE_RE.match(value.strip())
    if match is None:
        raise ValidationError("timecode must be HH:MM:SS:FF with frames 00-29", code="bad_timecode")
    hours, minutes, seconds, frames = (int(part) for part in match.groups())
    return ((hours * 60 + minutes) * 60 + seconds) * 30 + frames


# ------------------------------------------------------------------- lists


def _list_view(conn: sqlite3.Connection, list_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT cl.*, p.code AS production_code, p.status AS production_status,"
        " (SELECT COUNT(*) FROM cues c WHERE c.cue_list_id = cl.id"
        "   AND c.status = 'active') AS active_cues,"
        " (SELECT COUNT(*) FROM cues c WHERE c.cue_list_id = cl.id"
        "   AND c.status = 'cut') AS cut_cues"
        " FROM cue_lists cl JOIN productions p ON p.id = cl.production_id"
        " WHERE cl.id = ?",
        (list_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"cue list {list_id} not found", code="cue_list_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_cue_list(conn: sqlite3.Connection, list_id: int) -> dict[str, Any]:
    """Fetch one cue list with cue counts."""
    return _list_view(conn, list_id)


def add_cue_list(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    department: str,
    name: str,
) -> dict[str, Any]:
    """Start a draft cue list for one department of a production."""
    _choice(department, DEPARTMENTS, "department")
    clean_name = clean_text(name, "name", max_length=80)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']} and frozen",
                code="production_frozen",
            )
        clash = conn.execute(
            "SELECT id FROM cue_lists WHERE production_id = ? AND department = ?" " AND name = ?",
            (production["id"], department, clean_name),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{department} cue list {clean_name!r} already exists for" f" {production['code']}",
                code="cue_list_exists",
            )
        cursor = conn.execute(
            "INSERT INTO cue_lists (production_id, department, name) VALUES (?, ?, ?)",
            (production["id"], department, clean_name),
        )
        list_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cue_list.add",
            "cue_list",
            list_id,
            {"production": production["code"], "department": department, "name": clean_name},
        )
    return _list_view(conn, list_id)


def list_cue_lists(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    department: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List cue lists, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        clauses.append("cl.production_id = ?")
        params.append(production["id"])
    if department is not None:
        _choice(department, DEPARTMENTS, "department")
        clauses.append("cl.department = ?")
        params.append(department)
    if status is not None:
        _choice(status, LIST_STATUSES, "status")
        clauses.append("cl.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT cl.*, p.code AS production_code,"
        " (SELECT COUNT(*) FROM cues c WHERE c.cue_list_id = cl.id"
        "   AND c.status = 'active') AS active_cues"
        f" FROM cue_lists cl JOIN productions p ON p.id = cl.production_id {where}"
        " ORDER BY p.code, cl.department, cl.name",
        params,
    ).fetchall()
    return rows_list(rows)


def set_cue_list_status(
    conn: sqlite3.Connection, actor: str, list_id: int, status: str
) -> dict[str, Any]:
    """Lock, unlock or archive a cue list.

    Locking requires the production to have reached tech (before that
    the sheet is still being written); unlocking is refused once the
    production is running. Archiving is allowed from draft or locked,
    but not while the production is running on that sheet. Every
    lock/unlock bumps the revision so printed sheets can be told apart.
    """
    _choice(status, LIST_STATUSES, "status")
    with mutate(conn):
        cue_list = _list_view(conn, list_id)
        current = str(cue_list["status"])
        production_status = str(cue_list["production_status"])
        if status == current:
            raise StateError(f"cue list {list_id} is already {status}", code="cue_list_state")
        if status == "locked":
            if current != "draft":
                raise StateError(f"an {current} cue list cannot be locked", code="cue_list_state")
            if production_status not in LOCKABLE_FROM:
                raise StateError(
                    f"cannot lock cues while production is {production_status};"
                    " locking starts at tech",
                    code="cue_list_lock_early",
                )
            if int(cue_list["active_cues"]) == 0:
                raise StateError("cannot lock an empty cue list", code="cue_list_empty")
        elif status == "draft":
            if current != "locked":
                raise StateError(f"an {current} cue list cannot be unlocked", code="cue_list_state")
            if production_status == "running":
                raise StateError(
                    "cannot unlock cues while the production is running",
                    code="cue_list_unlock_running",
                )
        else:  # archived
            if production_status == "running" and current == "locked":
                raise StateError(
                    "cannot archive the locked sheet of a running production",
                    code="cue_list_archive_running",
                )
        conn.execute(
            "UPDATE cue_lists SET status = ?, revision = revision + 1 WHERE id = ?",
            (status, list_id),
        )
        audit.record(
            conn,
            actor,
            "cue_list.status",
            "cue_list",
            list_id,
            {"from": current, "to": status},
        )
    return _list_view(conn, list_id)


def _require_draft(cue_list: dict[str, Any]) -> None:
    if cue_list["status"] != "draft":
        raise StateError(
            f"cue list {cue_list['id']} is {cue_list['status']} and frozen",
            code="cue_list_frozen",
        )


# -------------------------------------------------------------------- cues


def _cue_view(row: sqlite3.Row) -> dict[str, Any]:
    result = dict(row)
    result["number"] = format_cue_number(int(result["number_tenths"]))
    return result


def _active_cues(conn: sqlite3.Connection, list_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM cues WHERE cue_list_id = ? AND status = 'active'" " ORDER BY number_tenths",
        (list_id,),
    ).fetchall()
    return [_cue_view(row) for row in rows]


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    list_id: int,
    *,
    number: str,
    label: str,
    act_number: int | None = None,
    scene_number: int | None = None,
    trigger_kind: str = "manual",
    follow_seconds: int = 0,
    timecode: str = "",
    fade_seconds: int = 0,
    warn_seconds: int = 30,
    standby_text: str = "",
    description: str = "",
) -> dict[str, Any]:
    """Add a cue to a draft list, enforcing trigger and ordering rules."""
    _choice(trigger_kind, TRIGGERS, "trigger")
    tenths = parse_cue_number(number)
    clean_label = clean_text(label, "label", max_length=120)
    bounded_int(fade_seconds, "fade_seconds", minimum=0, maximum=3600)
    bounded_int(warn_seconds, "warn_seconds", minimum=0, maximum=3600)
    bounded_int(follow_seconds, "follow_seconds", minimum=0, maximum=3600)
    if act_number is not None:
        bounded_int(act_number, "act_number", minimum=1, maximum=99)
    if scene_number is not None:
        bounded_int(scene_number, "scene_number", minimum=1, maximum=999)
        if act_number is None:
            raise ValidationError("a scene anchor needs an act number", code="scene_without_act")
    if trigger_kind == "auto_follow" and follow_seconds <= 0:
        raise ValidationError(
            "an auto-follow cue needs follow_seconds > 0", code="follow_seconds_required"
        )
    if trigger_kind != "auto_follow" and follow_seconds:
        raise ValidationError(
            "follow_seconds only applies to auto-follow cues", code="follow_seconds_unused"
        )
    frames: int | None = None
    if trigger_kind == "timecode":
        frames = _timecode_frames(timecode)
    elif timecode.strip():
        raise ValidationError("timecode only applies to timecode cues", code="timecode_unused")
    with mutate(conn):
        cue_list = _list_view(conn, list_id)
        _require_draft(cue_list)
        existing = _active_cues(conn, list_id)
        if any(int(cue["number_tenths"]) == tenths for cue in existing):
            raise ConflictError(
                f"cue {format_cue_number(tenths)} already exists on list {list_id}",
                code="cue_number_taken",
            )
        if trigger_kind == "auto_follow" and not any(
            int(cue["number_tenths"]) < tenths for cue in existing
        ):
            raise StateError(
                "an auto-follow cue needs an earlier cue to follow",
                code="auto_follow_first",
            )
        if frames is not None:
            for cue in existing:
                if cue["trigger_kind"] != "timecode":
                    continue
                other = _timecode_frames(str(cue["timecode"]))
                if int(cue["number_tenths"]) < tenths and other >= frames:
                    raise ConflictError(
                        f"timecode {timecode} does not run after cue {cue['number']}"
                        f" at {cue['timecode']}",
                        code="timecode_order",
                    )
                if int(cue["number_tenths"]) > tenths and other <= frames:
                    raise ConflictError(
                        f"timecode {timecode} does not run before cue {cue['number']}"
                        f" at {cue['timecode']}",
                        code="timecode_order",
                    )
        cursor = conn.execute(
            "INSERT INTO cues (cue_list_id, number_tenths, label, act_number,"
            " scene_number, trigger_kind, follow_seconds, timecode, fade_seconds,"
            " warn_seconds, standby_text, description)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                list_id,
                tenths,
                clean_label,
                act_number,
                scene_number,
                trigger_kind,
                follow_seconds,
                timecode.strip() if trigger_kind == "timecode" else "",
                fade_seconds,
                warn_seconds,
                clean_text(standby_text, "standby_text", max_length=200, allow_empty=True),
                clean_text(description, "description", max_length=500, allow_empty=True),
            ),
        )
        cue_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cue.add",
            "cue",
            cue_id,
            {"list": list_id, "number": format_cue_number(tenths), "label": clean_label},
        )
    row = conn.execute("SELECT * FROM cues WHERE id = ?", (cue_id,)).fetchone()
    row = require_not_none(row, "row")
    return _cue_view(row)


def cut_cue(conn: sqlite3.Connection, actor: str, list_id: int, number: str) -> dict[str, Any]:
    """Cut an active cue from a draft list, freeing its number.

    Cutting the cue an auto-follow chain hangs from is refused when it
    would leave an auto-follow cue with nothing earlier to follow.
    """
    tenths = parse_cue_number(number)
    with mutate(conn):
        cue_list = _list_view(conn, list_id)
        _require_draft(cue_list)
        existing = _active_cues(conn, list_id)
        target = next((cue for cue in existing if int(cue["number_tenths"]) == tenths), None)
        if target is None:
            raise NotFoundError(
                f"cue {format_cue_number(tenths)} not found on list {list_id}",
                code="cue_not_found",
            )
        remaining = [cue for cue in existing if int(cue["id"]) != int(target["id"])]
        for cue in remaining:
            if cue["trigger_kind"] == "auto_follow" and not any(
                int(other["number_tenths"]) < int(cue["number_tenths"]) for other in remaining
            ):
                raise StateError(
                    f"cutting cue {format_cue_number(tenths)} would strand"
                    f" auto-follow cue {cue['number']}",
                    code="auto_follow_stranded",
                )
        conn.execute("UPDATE cues SET status = 'cut' WHERE id = ?", (target["id"],))
        audit.record(
            conn,
            actor,
            "cue.cut",
            "cue",
            int(target["id"]),
            {"list": list_id, "number": format_cue_number(tenths)},
        )
    row = conn.execute("SELECT * FROM cues WHERE id = ?", (target["id"],)).fetchone()
    row = require_not_none(row, "row")
    return _cue_view(row)


def renumber_cues(
    conn: sqlite3.Connection, actor: str, list_id: int, *, start: int = 1, step: int = 1
) -> dict[str, Any]:
    """Renumber active cues sequentially, preserving order.

    Used after tech when fractional insertions have made the sheet
    messy. Refused on a locked list, and when the new numbers would
    collide with the tenths range.
    """
    bounded_int(start, "start", minimum=1, maximum=999)
    bounded_int(step, "step", minimum=1, maximum=100)
    with mutate(conn):
        cue_list = _list_view(conn, list_id)
        _require_draft(cue_list)
        existing = _active_cues(conn, list_id)
        if not existing:
            raise StateError("cannot renumber an empty cue list", code="cue_list_empty")
        mapping = [
            (int(cue["id"]), str(cue["number"]), format_cue_number((start + i * step) * 10))
            for i, cue in enumerate(existing)
        ]
        # Two passes via a large offset so the unique index never sees
        # a transient collision between old and new numbers.
        for cue_id, _old, _new in mapping:
            conn.execute("UPDATE cues SET number_tenths = 1000000 + id WHERE id = ?", (cue_id,))
        for index, (cue_id, _old, _new) in enumerate(mapping):
            conn.execute(
                "UPDATE cues SET number_tenths = ? WHERE id = ?",
                ((start + index * step) * 10, cue_id),
            )
        audit.record(
            conn,
            actor,
            "cue.renumber",
            "cue_list",
            list_id,
            {"start": start, "step": step, "cues": len(mapping)},
        )
    return {
        "list_id": list_id,
        "renumbered": [{"cue_id": cue_id, "from": old, "to": new} for cue_id, old, new in mapping],
    }


def cue_sheet(conn: sqlite3.Connection, list_id: int) -> dict[str, Any]:
    """The full calling sheet for a list, with derived warnings.

    Computes numbering gaps (whole numbers skipped between first and
    last), unanchored cues, total fade time, the longest auto-follow
    chain in seconds, and a standby line per cue.
    """
    cue_list = _list_view(conn, list_id)
    cues = _active_cues(conn, list_id)
    for cue in cues:
        anchor = ""
        if cue["act_number"] is not None:
            anchor = f"Act {cue['act_number']}"
            if cue["scene_number"] is not None:
                anchor += f" scene {cue['scene_number']}"
        cue["anchor"] = anchor
        standby = str(cue["standby_text"]).strip()
        cue["standby_line"] = standby or (
            f"Standby {cue_list['department']} cue {cue['number']}: {cue['label']}"
        )
    wholes = {int(cue["number_tenths"]) // 10 for cue in cues}
    gaps: list[int] = []
    if wholes:
        gaps = [n for n in range(min(wholes), max(wholes) + 1) if n not in wholes]
    longest_chain = 0
    chain = 0
    for cue in cues:
        if cue["trigger_kind"] == "auto_follow":
            chain += int(cue["follow_seconds"])
            longest_chain = max(longest_chain, chain)
        else:
            chain = 0
    return {
        "list": cue_list,
        "cues": cues,
        "cue_count": len(cues),
        "gaps": gaps,
        "unanchored": [str(cue["number"]) for cue in cues if not cue["anchor"]],
        "total_fade_seconds": sum(int(cue["fade_seconds"]) for cue in cues),
        "manual_cues": sum(1 for cue in cues if cue["trigger_kind"] == "manual"),
        "auto_follow_cues": sum(1 for cue in cues if cue["trigger_kind"] == "auto_follow"),
        "timecode_cues": sum(1 for cue in cues if cue["trigger_kind"] == "timecode"),
        "longest_auto_chain_seconds": longest_chain,
    }


# -------------------------------------------------------------- executions


def record_execution(
    conn: sqlite3.Connection,
    actor: str,
    *,
    performance_id: int,
    list_id: int,
    number: str,
    executed_at: str,
    result: str = "go",
    called_by: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Record what happened to one cue at one performance.

    The performance must belong to the list's production and be on sale
    or performed (a cancelled show calls no cues); the cue must be
    active on the list; one execution per cue per performance.
    """
    _choice(result, RESULTS, "result")
    tenths = parse_cue_number(number)
    moment = parse_datetime(executed_at, "executed_at")
    with mutate(conn):
        cue_list = _list_view(conn, list_id)
        performance = boxoffice.get_performance(conn, performance_id)
        if int(performance["production_id"]) != int(cue_list["production_id"]):
            raise ConflictError(
                f"performance {performance_id} is not a performance of"
                f" {cue_list['production_code']}",
                code="performance_production_mismatch",
            )
        if performance["status"] not in ("on_sale", "performed"):
            raise StateError(
                f"performance {performance_id} is {performance['status']};"
                " cues are only called at live performances",
                code="performance_not_live",
            )
        cue = conn.execute(
            "SELECT * FROM cues WHERE cue_list_id = ? AND number_tenths = ?"
            " AND status = 'active'",
            (list_id, tenths),
        ).fetchone()
        if cue is None:
            raise NotFoundError(
                f"cue {format_cue_number(tenths)} not found on list {list_id}",
                code="cue_not_found",
            )
        clash = conn.execute(
            "SELECT id FROM cue_executions WHERE performance_id = ? AND cue_id = ?",
            (performance_id, cue["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"cue {format_cue_number(tenths)} already recorded for"
                f" performance {performance_id}",
                code="cue_execution_exists",
            )
        cursor = conn.execute(
            "INSERT INTO cue_executions (performance_id, cue_id, executed_at,"
            " result, called_by, note) VALUES (?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                cue["id"],
                format_datetime(moment),
                result,
                clean_text(called_by, "called_by", max_length=80, allow_empty=True),
                clean_text(note, "note", max_length=300, allow_empty=True),
            ),
        )
        execution_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "cue.execute",
            "cue_execution",
            execution_id,
            {
                "performance": performance_id,
                "list": list_id,
                "number": format_cue_number(tenths),
                "result": result,
            },
        )
    row = conn.execute(
        "SELECT e.*, c.number_tenths, c.label, cl.department"
        " FROM cue_executions e JOIN cues c ON c.id = e.cue_id"
        " JOIN cue_lists cl ON cl.id = c.cue_list_id WHERE e.id = ?",
        (execution_id,),
    ).fetchone()
    row = require_not_none(row, "row")
    result_row = dict(row)
    result_row["number"] = format_cue_number(int(result_row["number_tenths"]))
    return result_row


def execution_report(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Calling accuracy for one performance across all its cue lists."""
    performance = boxoffice.get_performance(conn, performance_id)
    rows = conn.execute(
        "SELECT cl.id AS list_id, cl.department, cl.name,"
        " (SELECT COUNT(*) FROM cues c WHERE c.cue_list_id = cl.id"
        "   AND c.status = 'active') AS active_cues,"
        " COUNT(e.id) AS recorded,"
        " SUM(CASE WHEN e.result = 'go' THEN 1 ELSE 0 END) AS go_count,"
        " SUM(CASE WHEN e.result = 'late' THEN 1 ELSE 0 END) AS late_count,"
        " SUM(CASE WHEN e.result = 'missed' THEN 1 ELSE 0 END) AS missed_count,"
        " SUM(CASE WHEN e.result = 'held' THEN 1 ELSE 0 END) AS held_count"
        " FROM cue_lists cl"
        " LEFT JOIN cues c ON c.cue_list_id = cl.id AND c.status = 'active'"
        " LEFT JOIN cue_executions e ON e.cue_id = c.id AND e.performance_id = ?"
        " WHERE cl.production_id = ? AND cl.status != 'archived'"
        " GROUP BY cl.id ORDER BY cl.department, cl.name",
        (performance_id, performance["production_id"]),
    ).fetchall()
    lists = rows_list(rows)
    for entry in lists:
        for key in ("go_count", "late_count", "missed_count", "held_count"):
            entry[key] = int(entry[key] or 0)
        entry["unrecorded"] = int(entry["active_cues"]) - int(entry["recorded"])
    totals = {
        key: sum(int(entry[key]) for entry in lists)
        for key in (
            "active_cues",
            "recorded",
            "go_count",
            "late_count",
            "missed_count",
            "held_count",
            "unrecorded",
        )
    }
    recorded = totals["recorded"]
    totals["accuracy_bp"] = (totals["go_count"] * 10_000 // recorded) if recorded else 0
    problems = conn.execute(
        "SELECT e.result, e.note, c.number_tenths, c.label, cl.department"
        " FROM cue_executions e JOIN cues c ON c.id = e.cue_id"
        " JOIN cue_lists cl ON cl.id = c.cue_list_id"
        " WHERE e.performance_id = ? AND e.result != 'go'"
        " ORDER BY cl.department, c.number_tenths",
        (performance_id,),
    ).fetchall()
    problem_rows = []
    for row in problems:
        entry = dict(row)
        entry["number"] = format_cue_number(int(entry.pop("number_tenths")))
        problem_rows.append(entry)
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "lists": lists,
        "totals": totals,
        "problems": problem_rows,
    }
