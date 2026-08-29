"""Production notes: the director's and DSM's notes, closed properly.

Every rehearsal, tech, preview and performance generates notes —
"the Act 2 blackout is late", "Ophelia's entrance needs the practical
lit". In most companies they live in an email nobody can audit. Here a
**notes session** belongs to one production (optionally tied to the
performance that produced it) and walks ``open -> issued -> closed``.
Notes are added while the session is open or issued; closing is
refused while any major or show-stopper note is still unresolved, so
a session can only close when the serious problems are dealt with.

Each **note** carries a department, a severity, an optional scene
reference (validated against the production's script breakdown), an
optional assignee and a due date. Its state machine is
``open -> acknowledged -> actioned -> verified``, with ``wont_fix``
available from open/acknowledged only and always requiring a reason.
Verification is a separation-of-duties step: the person who actioned
a note cannot verify their own fix. Reports surface what a stage
manager actually asks for at the half: what is overdue, what is
aging, which department is carrying the backlog, who is overloaded,
and which scene keeps generating the same unresolved note.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions, records
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

SESSION_KINDS = ("rehearsal", "tech", "preview", "performance", "general")
SESSION_STATUSES = ("open", "issued", "closed")
DEPARTMENTS = (
    "acting",
    "lighting",
    "sound",
    "set",
    "costume",
    "props",
    "stage_management",
    "music",
    "choreography",
    "front_of_house",
    "other",
)
SEVERITIES = ("info", "minor", "major", "show_stopper")
NOTE_STATUSES = ("open", "acknowledged", "actioned", "verified", "wont_fix")
RESOLVED = ("verified", "wont_fix")
BLOCKING_SEVERITIES = ("major", "show_stopper")

SESSION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("issued", "closed"),
    "issued": ("closed",),
    "closed": (),
}
NOTE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("acknowledged", "wont_fix"),
    "acknowledged": ("actioned", "wont_fix"),
    "actioned": ("verified",),
    "verified": (),
    "wont_fix": (),
}
# Days a note may sit unresolved before it counts as overdue when the
# caller gave no explicit due date, by severity.
DEFAULT_DUE_DAYS = {"info": 14, "minor": 7, "major": 2, "show_stopper": 0}


def _session_row(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, p.code AS led_by_code"
        " FROM note_sessions s JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people p ON p.id = s.led_by_id"
        " WHERE s.production_id = ? AND s.code = ?",
        (production["id"], clean_code(code, "session code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"notes session {code} not found for {production_code}", code="session_not_found"
        )
    return dict(row)


def _note_counts(conn: sqlite3.Connection, session_id: int) -> dict[str, int]:
    counts = {status: 0 for status in NOTE_STATUSES}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM production_notes WHERE session_id = ?"
        " GROUP BY status",
        (session_id,),
    ).fetchall():
        counts[row["status"]] = int(row["n"])
    counts["total"] = sum(counts[status] for status in NOTE_STATUSES)
    counts["unresolved"] = counts["total"] - counts["verified"] - counts["wont_fix"]
    counts["blocking"] = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM production_notes WHERE session_id = ?"
            " AND severity IN ('major', 'show_stopper')"
            " AND status NOT IN ('verified', 'wont_fix')",
            (session_id,),
        ).fetchone()["n"]
    )
    return counts


def _session_view(conn: sqlite3.Connection, session: dict[str, Any]) -> dict[str, Any]:
    view = dict(session)
    view["counts"] = _note_counts(conn, int(session["id"]))
    return view


def add_session(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    kind: str = "rehearsal",
    held_on: str,
    performance_id: int | None = None,
    led_by: str = "",
    summary: str = "",
) -> dict[str, Any]:
    """Open a notes session for a production."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        session_code = clean_code(code, "session code")
        _choice(kind, SESSION_KINDS, "kind")
        held = parse_date(held_on, "held_on")
        led_by_id: int | None = None
        if led_by:
            led_by_id = int(people.get_person(conn, led_by)["id"])
        if performance_id is not None:
            perf = conn.execute(
                "SELECT production_id FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if perf is None:
                raise NotFoundError(
                    f"performance {performance_id} not found", code="performance_not_found"
                )
            if int(perf["production_id"]) != int(production["id"]):
                raise ValidationError(
                    "performance belongs to a different production",
                    code="performance_mismatch",
                )
        if conn.execute(
            "SELECT id FROM note_sessions WHERE production_id = ? AND code = ?",
            (production["id"], session_code),
        ).fetchone():
            raise ConflictError(f"session {session_code} already exists", code="session_exists")
        cursor = conn.execute(
            "INSERT INTO note_sessions (production_id, code, kind, held_on,"
            " performance_id, led_by_id, summary) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                session_code,
                kind,
                held.isoformat(),
                performance_id,
                led_by_id,
                clean_text(summary, "summary", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "notes.session_add",
            "note_session",
            int(cursor.lastrowid or 0),
            {"production": production_code, "code": session_code, "kind": kind},
        )
    return get_session(conn, production_code, session_code)


def get_session(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """One session with its note counts."""
    return _session_view(conn, _session_row(conn, production_code, code))


def list_sessions(
    conn: sqlite3.Connection, production_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Sessions for a production, newest first."""
    production = productions.get_production(conn, production_code)
    query = (
        "SELECT s.*, pr.code AS production_code, p.code AS led_by_code"
        " FROM note_sessions s JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people p ON p.id = s.led_by_id WHERE s.production_id = ?"
    )
    params: list[Any] = [production["id"]]
    if status is not None:
        query += " AND s.status = ?"
        params.append(_choice(status, SESSION_STATUSES, "status"))
    query += " ORDER BY s.held_on DESC, s.id DESC"
    return [_session_view(conn, row) for row in rows_list(conn.execute(query, params).fetchall())]


def set_session_status(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str, status: str
) -> dict[str, Any]:
    """Issue or close a session; closing refuses unresolved serious notes."""
    _choice(status, SESSION_STATUSES, "status")
    with mutate(conn):
        session = _session_row(conn, production_code, code)
        if status not in SESSION_TRANSITIONS[str(session["status"])]:
            raise StateError(
                f"session {code} cannot move {session['status']} -> {status}",
                code="bad_session_transition",
            )
        if status == "issued" and _note_counts(conn, int(session["id"]))["total"] == 0:
            raise StateError("cannot issue a session with no notes", code="session_empty")
        if status == "closed":
            blocking = _note_counts(conn, int(session["id"]))["blocking"]
            if blocking:
                raise StateError(
                    f"{blocking} major/show-stopper note(s) still unresolved",
                    code="session_blocked",
                )
        conn.execute("UPDATE note_sessions SET status = ? WHERE id = ?", (status, session["id"]))
        audit.record(
            conn,
            actor,
            "notes.session_status",
            "note_session",
            int(session["id"]),
            {"code": session["code"], "status": status},
        )
    return get_session(conn, production_code, code)


def _scene_id(
    conn: sqlite3.Connection, production_id: int, act_number: int, scene_number: int
) -> int:
    row = conn.execute(
        "SELECT sc.id FROM scenes sc JOIN acts a ON a.id = sc.act_id"
        " WHERE a.production_id = ? AND a.act_number = ? AND sc.scene_number = ?",
        (production_id, act_number, scene_number),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"act {act_number} scene {scene_number} not in the script breakdown",
            code="scene_not_found",
        )
    return int(row["id"])


def add_note(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    session_code: str,
    *,
    department: str,
    text: str,
    severity: str = "minor",
    assignee: str = "",
    act_number: int | None = None,
    scene_number: int | None = None,
    due_on: str = "",
) -> dict[str, Any]:
    """Raise one note in an open or issued session."""
    _choice(department, DEPARTMENTS, "department")
    _choice(severity, SEVERITIES, "severity")
    body = clean_text(text, "text", max_length=1000)
    with mutate(conn):
        session = _session_row(conn, production_code, session_code)
        if session["status"] == "closed":
            raise StateError("session is closed; notes are locked", code="session_closed")
        if (act_number is None) != (scene_number is None):
            raise ValidationError(
                "act_number and scene_number must be given together", code="scene_reference"
            )
        assignee_id: int | None = None
        if assignee:
            assignee_id = int(people.get_person(conn, assignee)["id"])
        held = date.fromisoformat(str(session["held_on"]))
        if due_on:
            due = parse_date(due_on, "due_on")
            if due < held:
                raise ValidationError(
                    "due_on is before the session date", code="due_before_session"
                )
        else:
            due = held + timedelta(days=DEFAULT_DUE_DAYS[severity])
        scene_id: int | None = None
        if act_number is not None and scene_number is not None:
            bounded_int(act_number, "act_number", minimum=1, maximum=20)
            bounded_int(scene_number, "scene_number", minimum=1, maximum=99)
            scene_id = _scene_id(conn, int(session["production_id"]), act_number, scene_number)
        number = int(
            conn.execute(
                "SELECT COALESCE(MAX(number), 0) + 1 AS n FROM production_notes"
                " WHERE session_id = ?",
                (session["id"],),
            ).fetchone()["n"]
        )
        cursor = conn.execute(
            "INSERT INTO production_notes (session_id, number, department, severity,"
            " text, assignee_id, scene_id, due_on, raised_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session["id"],
                number,
                department,
                severity,
                body,
                assignee_id,
                scene_id,
                due.isoformat(),
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "notes.note_add",
            "production_note",
            int(cursor.lastrowid or 0),
            {
                "session": session["code"],
                "number": number,
                "department": department,
                "severity": severity,
            },
        )
        note_id = int(cursor.lastrowid or 0)
    return get_note(conn, production_code, session_code, _note_number(conn, note_id))


def _note_number(conn: sqlite3.Connection, note_id: int) -> int:
    row = conn.execute("SELECT number FROM production_notes WHERE id = ?", (note_id,)).fetchone()
    return int(row["number"])


def _note_view(conn: sqlite3.Connection, note_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT n.*, s.code AS session_code, pr.code AS production_code,"
        " p.code AS assignee_code, a.act_number, sc.scene_number"
        " FROM production_notes n"
        " JOIN note_sessions s ON s.id = n.session_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people p ON p.id = n.assignee_id"
        " LEFT JOIN scenes sc ON sc.id = n.scene_id"
        " LEFT JOIN acts a ON a.id = sc.act_id"
        " WHERE n.id = ?",
        (note_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"note {note_id} not found", code="note_not_found")
    return dict(row)


def get_note(
    conn: sqlite3.Connection, production_code: str, session_code: str, number: int
) -> dict[str, Any]:
    """One note by session and its number within the session."""
    session = _session_row(conn, production_code, session_code)
    row = conn.execute(
        "SELECT id FROM production_notes WHERE session_id = ? AND number = ?",
        (session["id"], number),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"note {number} not found in session {session_code}", code="note_not_found"
        )
    return _note_view(conn, int(row["id"]))


def list_notes(
    conn: sqlite3.Connection,
    production_code: str,
    session_code: str | None = None,
    *,
    status: str | None = None,
    department: str | None = None,
    assignee: str | None = None,
) -> list[dict[str, Any]]:
    """Notes for a production (optionally one session), oldest first."""
    production = productions.get_production(conn, production_code)
    query = (
        "SELECT n.id FROM production_notes n JOIN note_sessions s ON s.id = n.session_id"
        " WHERE s.production_id = ?"
    )
    params: list[Any] = [production["id"]]
    if session_code is not None:
        query += " AND s.code = ?"
        params.append(clean_code(session_code, "session code"))
    if status is not None:
        query += " AND n.status = ?"
        params.append(_choice(status, NOTE_STATUSES, "status"))
    if department is not None:
        query += " AND n.department = ?"
        params.append(_choice(department, DEPARTMENTS, "department"))
    if assignee is not None:
        query += " AND n.assignee_id = ?"
        params.append(int(people.get_person(conn, assignee)["id"]))
    query += " ORDER BY s.held_on, s.id, n.number"
    return [_note_view(conn, int(row["id"])) for row in conn.execute(query, params).fetchall()]


def set_note_status(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    session_code: str,
    number: int,
    status: str,
    *,
    on: str,
    resolution: str = "",
) -> dict[str, Any]:
    """Advance a note through its state machine, stamping who and when."""
    _choice(status, NOTE_STATUSES, "status")
    when = parse_date(on, "on")
    with mutate(conn):
        note = get_note(conn, production_code, session_code, number)
        if status not in NOTE_TRANSITIONS[str(note["status"])]:
            raise StateError(
                f"note {number} cannot move {note['status']} -> {status}",
                code="bad_note_transition",
            )
        if status == "wont_fix" and not resolution.strip():
            raise ValidationError("wont_fix requires a resolution reason", code="reason_required")
        if status == "verified" and note["actioned_by"] == actor:
            raise StateError(
                "the person who actioned a note cannot verify their own fix",
                code="self_verification",
            )
        stamp_columns = {
            "acknowledged": ("acknowledged_by", "acknowledged_on"),
            "actioned": ("actioned_by", "actioned_on"),
            "verified": ("verified_by", "verified_on"),
            "wont_fix": ("verified_by", "verified_on"),
        }
        by_column, on_column = stamp_columns[status]
        records.require_identifier(
            by_column,
            frozenset({"acknowledged_by", "actioned_by", "verified_by"}),
            "column",
        )
        records.require_identifier(
            on_column,
            frozenset({"acknowledged_on", "actioned_on", "verified_on"}),
            "column",
        )
        conn.execute(
            f"UPDATE production_notes SET status = ?, {by_column} = ?, {on_column} = ?,"
            " resolution = CASE WHEN ? != '' THEN ? ELSE resolution END WHERE id = ?",
            (
                status,
                actor,
                when.isoformat(),
                clean_text(resolution, "resolution", max_length=500, allow_empty=True),
                clean_text(resolution, "resolution", max_length=500, allow_empty=True),
                note["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "notes.note_status",
            "production_note",
            int(note["id"]),
            {"session": session_code, "number": number, "status": status},
        )
    return get_note(conn, production_code, session_code, number)


def assign_note(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    session_code: str,
    number: int,
    assignee: str,
) -> dict[str, Any]:
    """(Re)assign an unresolved note to a person."""
    with mutate(conn):
        note = get_note(conn, production_code, session_code, number)
        if note["status"] in RESOLVED:
            raise StateError("resolved notes cannot be reassigned", code="note_resolved")
        person = people.get_person(conn, assignee)
        conn.execute(
            "UPDATE production_notes SET assignee_id = ? WHERE id = ?",
            (person["id"], note["id"]),
        )
        audit.record(
            conn,
            actor,
            "notes.note_assign",
            "production_note",
            int(note["id"]),
            {"session": session_code, "number": number, "assignee": person["code"]},
        )
    return get_note(conn, production_code, session_code, number)


def overdue_report(conn: sqlite3.Connection, production_code: str, *, as_of: str) -> dict[str, Any]:
    """Unresolved notes past due, worst first, with aging buckets."""
    production = productions.get_production(conn, production_code)
    asof = parse_date(as_of, "as_of")
    rows = conn.execute(
        "SELECT n.id, n.due_on, n.severity FROM production_notes n"
        " JOIN note_sessions s ON s.id = n.session_id"
        " WHERE s.production_id = ? AND n.status NOT IN ('verified', 'wont_fix')"
        " AND n.due_on < ?",
        (production["id"], asof.isoformat()),
    ).fetchall()
    severity_rank = {name: index for index, name in enumerate(SEVERITIES)}
    notes = []
    buckets = {"1_2_days": 0, "3_7_days": 0, "over_7_days": 0}
    for row in rows:
        days = (asof - date.fromisoformat(str(row["due_on"]))).days
        if days <= 2:
            buckets["1_2_days"] += 1
        elif days <= 7:
            buckets["3_7_days"] += 1
        else:
            buckets["over_7_days"] += 1
        view = _note_view(conn, int(row["id"]))
        view["days_overdue"] = days
        notes.append(view)
    notes.sort(key=lambda n: (-severity_rank[str(n["severity"])], -int(n["days_overdue"])))
    return {
        "production_code": production["code"],
        "as_of": asof.isoformat(),
        "overdue": len(notes),
        "buckets": buckets,
        "show_stoppers": sum(1 for n in notes if n["severity"] == "show_stopper"),
        "notes": notes,
    }


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Backlog by department and assignee, plus repeat-scene hotspots."""
    production = productions.get_production(conn, production_code)
    by_department = rows_list(
        conn.execute(
            "SELECT n.department,"
            " COUNT(*) AS total,"
            " SUM(CASE WHEN n.status NOT IN ('verified', 'wont_fix') THEN 1 ELSE 0 END)"
            "   AS unresolved,"
            " SUM(CASE WHEN n.severity IN ('major', 'show_stopper')"
            "      AND n.status NOT IN ('verified', 'wont_fix') THEN 1 ELSE 0 END)"
            "   AS blocking"
            " FROM production_notes n JOIN note_sessions s ON s.id = n.session_id"
            " WHERE s.production_id = ? GROUP BY n.department"
            " ORDER BY unresolved DESC, n.department",
            (production["id"],),
        ).fetchall()
    )
    by_assignee = rows_list(
        conn.execute(
            "SELECT p.code AS assignee_code, COUNT(*) AS unresolved,"
            " SUM(CASE WHEN n.severity IN ('major', 'show_stopper') THEN 1 ELSE 0 END)"
            "   AS blocking"
            " FROM production_notes n JOIN note_sessions s ON s.id = n.session_id"
            " JOIN people p ON p.id = n.assignee_id"
            " WHERE s.production_id = ? AND n.status NOT IN ('verified', 'wont_fix')"
            " GROUP BY p.code ORDER BY unresolved DESC, p.code",
            (production["id"],),
        ).fetchall()
    )
    unassigned = int(
        conn.execute(
            "SELECT COUNT(*) AS n FROM production_notes n"
            " JOIN note_sessions s ON s.id = n.session_id"
            " WHERE s.production_id = ? AND n.assignee_id IS NULL"
            " AND n.status NOT IN ('verified', 'wont_fix')",
            (production["id"],),
        ).fetchone()["n"]
    )
    hotspots = rows_list(
        conn.execute(
            "SELECT a.act_number, sc.scene_number, n.department, COUNT(*) AS unresolved"
            " FROM production_notes n JOIN note_sessions s ON s.id = n.session_id"
            " JOIN scenes sc ON sc.id = n.scene_id JOIN acts a ON a.id = sc.act_id"
            " WHERE s.production_id = ? AND n.status NOT IN ('verified', 'wont_fix')"
            " GROUP BY a.act_number, sc.scene_number, n.department"
            " HAVING COUNT(*) >= 2 ORDER BY unresolved DESC, a.act_number, sc.scene_number",
            (production["id"],),
        ).fetchall()
    )
    sessions = list_sessions(conn, production_code)
    return {
        "production_code": production["code"],
        "sessions": len(sessions),
        "open_sessions": sum(1 for s in sessions if s["status"] != "closed"),
        "by_department": by_department,
        "by_assignee": by_assignee,
        "unassigned_unresolved": unassigned,
        "scene_hotspots": hotspots,
    }


def session_report(
    conn: sqlite3.Connection, production_code: str, session_code: str
) -> dict[str, Any]:
    """One session with every note, for the notes call sheet."""
    session = get_session(conn, production_code, session_code)
    session["notes"] = list_notes(conn, production_code, session_code)
    return session
