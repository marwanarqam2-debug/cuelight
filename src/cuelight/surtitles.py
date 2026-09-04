"""Surtitles, captions and the people who run them.

A **script** is one production in one language, either ``surtitle``
(translated dialogue shown above the stage) or ``caption`` (same-language
text including sound cues for deaf audiences). A script is worked on as
numbered **revisions** walking ``draft -> in_review -> approved ->
locked``; a locked revision is immutable, and locking a newer revision
supersedes the previously locked one, so exactly one revision per script
is ever show-ready. Cue lines live inside a revision: sequence, optional
act/scene reference, offset and duration in seconds, speaker and text.
Reading speed is computed per cue (characters per second); cues faster
than :data:`MAX_READING_CPS` are flagged everywhere they surface.

Translation work is assigned per revision to a named translator for a
fee in integer USD cents with a deadline; delivery records whether it
landed late, and acceptance — like revision approval — is a
separation-of-duties step: the translator cannot sign off their own work.

**Boards** are the display hardware at a venue (LED board, projector,
tablets), each with a line count and characters-per-line capacity. A
cue fits a board when its wrapped line count and longest word fit; a
performance **assignment** binds a locked revision, a board and a named
operator to one performance and refuses cues that overflow the board,
a second live assignment in the same language and kind, a board or
operator already committed to an overlapping performance, and boards
that are not active or not at the performance's venue/stage. The show
itself is a **run**: started, advanced cue by cue, incidents logged
(missed cue, freeze, wrong language, board failure), then finished —
completing short of the final cue needs a note explaining why.

Reports answer the access manager's questions: which upcoming
performances lack a locked script, board or operator (readiness), how
complete and readable each script is against the production runtime
(coverage), and what translation has cost and how often it was late
(fees).
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, people, productions, records, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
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

SCRIPT_KINDS = ("surtitle", "caption")
SCRIPT_STATUSES = ("active", "archived")
REVISION_STATUSES = ("draft", "in_review", "approved", "locked", "superseded")
REVISION_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("in_review",),
    "in_review": ("approved", "draft"),
    "approved": ("locked", "draft"),
    "locked": (),
    "superseded": (),
}
TRANSLATION_STATUSES = ("assigned", "delivered", "accepted", "cancelled")
BOARD_KINDS = ("led", "projector", "tablet", "other")
BOARD_STATUSES = ("active", "maintenance", "retired")
ASSIGNMENT_STATUSES = ("scheduled", "completed", "cancelled")
RUN_STATUSES = ("running", "completed", "abandoned")
INCIDENT_KINDS = (
    "missed_cue",
    "freeze",
    "wrong_language",
    "board_failure",
    "late_start",
    "other",
)
SEVERITIES = ("minor", "major", "show_stopper")
# Above this many characters per second most audiences cannot keep up;
# cues over the line are flagged, not refused, while drafting.
MAX_READING_CPS = 20.0
MAX_CUE_CHARS = 240
_LANGUAGE_RE = re.compile(r"^[a-z]{2,3}(-[a-z]{2})?$")


def _language(value: str) -> str:
    language = value.strip().lower()
    if not _LANGUAGE_RE.match(language):
        raise ValidationError(
            "language must be a code like 'en', 'fr' or 'pt-br'", code="bad_language"
        )
    return language


# ------------------------------------------------------------------ scripts


def _script_row(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, pr.runtime_minutes"
        " FROM surtitle_scripts s JOIN productions pr ON pr.id = s.production_id"
        " WHERE s.production_id = ? AND s.code = ?",
        (production["id"], clean_code(code, "script code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"surtitle script {code} not found for {production_code}",
            code="script_not_found",
        )
    return dict(row)


def _revision_counts(conn: sqlite3.Connection, script_id: int) -> dict[str, int]:
    counts = {status: 0 for status in REVISION_STATUSES}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM surtitle_revisions WHERE script_id = ?"
        " GROUP BY status",
        (script_id,),
    ).fetchall():
        counts[row["status"]] = int(row["n"])
    counts["total"] = sum(counts[status] for status in REVISION_STATUSES)
    return counts


def _script_view(conn: sqlite3.Connection, script: dict[str, Any]) -> dict[str, Any]:
    view = dict(script)
    view["revisions"] = _revision_counts(conn, int(script["id"]))
    locked = conn.execute(
        "SELECT revision_number FROM surtitle_revisions"
        " WHERE script_id = ? AND status = 'locked'",
        (script["id"],),
    ).fetchone()
    view["locked_revision"] = int(locked["revision_number"]) if locked else None
    return view


def add_script(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    *,
    code: str,
    language: str,
    kind: str = "surtitle",
    title: str = "",
) -> dict[str, Any]:
    """Open a surtitle/caption script for a production in one language."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        script_code = clean_code(code, "script code")
        _choice(kind, SCRIPT_KINDS, "kind")
        lang = _language(language)
        if conn.execute(
            "SELECT id FROM surtitle_scripts WHERE production_id = ? AND code = ?",
            (production["id"], script_code),
        ).fetchone():
            raise ConflictError(f"script {script_code} already exists", code="script_exists")
        clash = conn.execute(
            "SELECT code FROM surtitle_scripts WHERE production_id = ?"
            " AND language = ? AND kind = ?",
            (production["id"], lang, kind),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"{production['code']} already has a {lang} {kind} script ({clash['code']})",
                code="script_language_exists",
            )
        cursor = conn.execute(
            "INSERT INTO surtitle_scripts (production_id, code, language, kind, title)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                production["id"],
                script_code,
                lang,
                kind,
                clean_text(title, "title", allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "surtitle.script_add",
            "surtitle_script",
            int(cursor.lastrowid or 0),
            {"production": production["code"], "code": script_code, "language": lang},
        )
    return get_script(conn, production_code, script_code)


def get_script(conn: sqlite3.Connection, production_code: str, code: str) -> dict[str, Any]:
    """One script with revision counts and its locked revision, if any."""
    return _script_view(conn, _script_row(conn, production_code, code))


def list_scripts(
    conn: sqlite3.Connection,
    production_code: str,
    *,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Scripts for a production, by language."""
    production = productions.get_production(conn, production_code)
    query = (
        "SELECT s.*, pr.code AS production_code, pr.runtime_minutes"
        " FROM surtitle_scripts s JOIN productions pr ON pr.id = s.production_id"
        " WHERE s.production_id = ?"
    )
    params: list[Any] = [production["id"]]
    if status is not None:
        query += " AND s.status = ?"
        params.append(_choice(status, SCRIPT_STATUSES, "status"))
    if kind is not None:
        query += " AND s.kind = ?"
        params.append(_choice(kind, SCRIPT_KINDS, "kind"))
    query += " ORDER BY s.language, s.kind, s.code"
    return [_script_view(conn, row) for row in rows_list(conn.execute(query, params).fetchall())]


def archive_script(
    conn: sqlite3.Connection, actor: str, production_code: str, code: str
) -> dict[str, Any]:
    """Archive a script; refused while a performance still needs it."""
    with mutate(conn):
        script = _script_row(conn, production_code, code)
        if script["status"] == "archived":
            raise StateError(f"script {script['code']} is already archived", code="no_change")
        live = conn.execute(
            "SELECT COUNT(*) AS n FROM surtitle_assignments"
            " WHERE script_id = ? AND status = 'scheduled'",
            (script["id"],),
        ).fetchone()["n"]
        if live:
            raise StateError(
                f"script {script['code']} still has {live} scheduled assignment(s)",
                code="script_in_use",
            )
        conn.execute(
            "UPDATE surtitle_scripts SET status = 'archived' WHERE id = ?", (script["id"],)
        )
        audit.record(
            conn, actor, "surtitle.script_archive", "surtitle_script", int(script["id"]), {}
        )
    return get_script(conn, production_code, code)


# ---------------------------------------------------------------- revisions


def _revision_row(
    conn: sqlite3.Connection, production_code: str, code: str, revision_number: int
) -> dict[str, Any]:
    script = _script_row(conn, production_code, code)
    row = conn.execute(
        "SELECT r.*, p.code AS reviewer_code FROM surtitle_revisions r"
        " LEFT JOIN people p ON p.id = r.reviewer_id"
        " WHERE r.script_id = ? AND r.revision_number = ?",
        (script["id"], revision_number),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"revision {revision_number} not found for script {code}",
            code="revision_not_found",
        )
    result = dict(row)
    result["script"] = script
    return result


def _cue_stats(conn: sqlite3.Connection, revision_id: int) -> dict[str, Any]:
    rows = conn.execute(
        "SELECT text, duration_seconds, offset_seconds FROM surtitle_cues"
        " WHERE revision_id = ? ORDER BY sequence",
        (revision_id,),
    ).fetchall()
    speeds = [len(row["text"]) / int(row["duration_seconds"]) for row in rows]
    return {
        "cues": len(rows),
        "characters": sum(len(row["text"]) for row in rows),
        "display_seconds": sum(int(row["duration_seconds"]) for row in rows),
        "last_offset_seconds": max((int(row["offset_seconds"]) for row in rows), default=0),
        "over_speed_cues": sum(1 for speed in speeds if speed > MAX_READING_CPS),
        "avg_chars_per_second": round(sum(speeds) / len(speeds), 2) if speeds else 0.0,
        "max_chars_per_second": round(max(speeds), 2) if speeds else 0.0,
    }


def _revision_view(conn: sqlite3.Connection, revision: dict[str, Any]) -> dict[str, Any]:
    view = {key: value for key, value in revision.items() if key != "script"}
    script = revision["script"]
    view["production_code"] = script["production_code"]
    view["script_code"] = script["code"]
    view["language"] = script["language"]
    view["kind"] = script["kind"]
    view.update(_cue_stats(conn, int(revision["id"])))
    return view


def add_revision(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    *,
    notes: str = "",
    copy_from: int | None = None,
) -> dict[str, Any]:
    """Start the next draft revision, optionally copying an older one's cues."""
    with mutate(conn):
        script = _script_row(conn, production_code, code)
        if script["status"] == "archived":
            raise StateError(f"script {script['code']} is archived", code="script_archived")
        source: dict[str, Any] | None = None
        if copy_from is not None:
            source = _revision_row(conn, production_code, code, copy_from)
        number = int(
            conn.execute(
                "SELECT COALESCE(MAX(revision_number), 0) + 1 AS n"
                " FROM surtitle_revisions WHERE script_id = ?",
                (script["id"],),
            ).fetchone()["n"]
        )
        cursor = conn.execute(
            "INSERT INTO surtitle_revisions (script_id, revision_number, notes)"
            " VALUES (?, ?, ?)",
            (script["id"], number, clean_text(notes, "notes", max_length=500, allow_empty=True)),
        )
        revision_id = int(cursor.lastrowid or 0)
        copied = 0
        if source is not None:
            copied = conn.execute(
                "INSERT INTO surtitle_cues (revision_id, sequence, act_number,"
                " scene_number, offset_seconds, duration_seconds, speaker, text)"
                " SELECT ?, sequence, act_number, scene_number, offset_seconds,"
                " duration_seconds, speaker, text FROM surtitle_cues"
                " WHERE revision_id = ?",
                (revision_id, source["id"]),
            ).rowcount
        audit.record(
            conn,
            actor,
            "surtitle.revision_add",
            "surtitle_revision",
            revision_id,
            {"script": script["code"], "revision": number, "copied_cues": copied},
        )
    return get_revision(conn, production_code, code, number)


def get_revision(
    conn: sqlite3.Connection, production_code: str, code: str, revision_number: int
) -> dict[str, Any]:
    """One revision with cue statistics."""
    return _revision_view(conn, _revision_row(conn, production_code, code, revision_number))


def list_revisions(
    conn: sqlite3.Connection, production_code: str, code: str
) -> list[dict[str, Any]]:
    """Every revision of a script, oldest first."""
    script = _script_row(conn, production_code, code)
    rows = conn.execute(
        "SELECT r.*, p.code AS reviewer_code FROM surtitle_revisions r"
        " LEFT JOIN people p ON p.id = r.reviewer_id"
        " WHERE r.script_id = ? ORDER BY r.revision_number",
        (script["id"],),
    ).fetchall()
    views = []
    for row in rows_list(rows):
        row["script"] = script
        views.append(_revision_view(conn, row))
    return views


def _translator_of(conn: sqlite3.Connection, revision_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT t.*, p.code AS translator_code FROM surtitle_translations t"
        " JOIN people p ON p.id = t.translator_id"
        " WHERE t.revision_id = ? AND t.status != 'cancelled'"
        " ORDER BY t.id DESC LIMIT 1",
        (revision_id,),
    ).fetchone()
    return dict(row) if row else None


def set_revision_status(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    revision_number: int,
    status: str,
    *,
    on: str,
    reviewer: str = "",
) -> dict[str, Any]:
    """Walk a revision through review, approval and locking.

    Submitting needs at least one cue. Approval names a reviewer who is
    not the translator. Locking supersedes any previously locked
    revision of the same script in the same transaction.
    """
    _choice(status, REVISION_STATUSES, "status")
    when = parse_date(on, "on")
    with mutate(conn):
        revision = _revision_row(conn, production_code, code, revision_number)
        current = str(revision["status"])
        if status not in REVISION_TRANSITIONS[current]:
            raise StateError(
                f"revision {revision_number} cannot move from {current} to {status}",
                code="bad_transition",
            )
        reviewer_id: int | None = None
        if status == "approved":
            if not reviewer:
                raise ValidationError("approval needs --reviewer PERSON", code="reviewer_required")
            person = people.get_person(conn, reviewer)
            translator = _translator_of(conn, int(revision["id"]))
            if translator is not None and int(translator["translator_id"]) == int(person["id"]):
                raise StateError(
                    "the translator cannot approve their own revision",
                    code="separation_of_duties",
                )
            reviewer_id = int(person["id"])
        if status == "in_review":
            cues = conn.execute(
                "SELECT COUNT(*) AS n FROM surtitle_cues WHERE revision_id = ?",
                (revision["id"],),
            ).fetchone()["n"]
            if not cues:
                raise StateError(
                    "a revision with no cues cannot go to review", code="revision_empty"
                )
            conn.execute(
                "UPDATE surtitle_revisions SET status = 'in_review', submitted_on = ?"
                " WHERE id = ?",
                (when.isoformat(), revision["id"]),
            )
        elif status == "approved":
            conn.execute(
                "UPDATE surtitle_revisions SET status = 'approved', approved_on = ?,"
                " reviewer_id = ? WHERE id = ?",
                (when.isoformat(), reviewer_id, revision["id"]),
            )
        elif status == "locked":
            conn.execute(
                "UPDATE surtitle_revisions SET status = 'superseded'"
                " WHERE script_id = ? AND status = 'locked'",
                (revision["script_id"],),
            )
            conn.execute(
                "UPDATE surtitle_revisions SET status = 'locked', locked_on = ?" " WHERE id = ?",
                (when.isoformat(), revision["id"]),
            )
        else:  # back to draft for rework
            conn.execute(
                "UPDATE surtitle_revisions SET status = 'draft', submitted_on = NULL,"
                " approved_on = NULL, reviewer_id = NULL WHERE id = ?",
                (revision["id"],),
            )
        audit.record(
            conn,
            actor,
            "surtitle.revision_status",
            "surtitle_revision",
            int(revision["id"]),
            {"from": current, "to": status, "on": when.isoformat()},
        )
    return get_revision(conn, production_code, code, revision_number)


# --------------------------------------------------------------------- cues


def _cue_view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    speed = len(str(row["text"])) / int(row["duration_seconds"])
    view["characters"] = len(str(row["text"]))
    view["chars_per_second"] = round(speed, 2)
    view["over_speed"] = speed > MAX_READING_CPS
    return view


def _editable_revision(
    conn: sqlite3.Connection, production_code: str, code: str, revision_number: int
) -> dict[str, Any]:
    revision = _revision_row(conn, production_code, code, revision_number)
    if revision["status"] not in ("draft", "in_review"):
        raise StateError(
            f"revision {revision_number} is {revision['status']} and cannot be edited",
            code="revision_immutable",
        )
    return revision


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    revision_number: int,
    *,
    sequence: int,
    text: str,
    offset_seconds: int = 0,
    duration_seconds: int = 4,
    act_number: int | None = None,
    scene_number: int | None = None,
    speaker: str = "",
) -> dict[str, Any]:
    """Add one cue line to a draft/in-review revision."""
    with mutate(conn):
        revision = _editable_revision(conn, production_code, code, revision_number)
        bounded_int(sequence, "sequence", minimum=1, maximum=100_000)
        bounded_int(offset_seconds, "offset_seconds", minimum=0, maximum=24 * 3600)
        bounded_int(duration_seconds, "duration_seconds", minimum=1, maximum=120)
        if act_number is not None:
            bounded_int(act_number, "act_number", minimum=1, maximum=100)
        if scene_number is not None:
            if act_number is None:
                raise ValidationError("scene_number needs act_number", code="scene_without_act")
            bounded_int(scene_number, "scene_number", minimum=1, maximum=200)
            scene = conn.execute(
                "SELECT sc.id FROM scenes sc JOIN acts a ON a.id = sc.act_id"
                " WHERE a.production_id = ? AND a.act_number = ? AND sc.scene_number = ?",
                (revision["script"]["production_id"], act_number, scene_number),
            ).fetchone()
            if scene is None:
                raise NotFoundError(
                    f"act {act_number} scene {scene_number} is not in the script breakdown",
                    code="scene_not_found",
                )
        cue_text = clean_text(text, "text", max_length=MAX_CUE_CHARS)
        if conn.execute(
            "SELECT id FROM surtitle_cues WHERE revision_id = ? AND sequence = ?",
            (revision["id"], sequence),
        ).fetchone():
            raise ConflictError(f"cue {sequence} already exists", code="cue_exists")
        # Offsets must not run backwards as sequence advances: the operator
        # advances in order, so a later cue shown earlier is a data error.
        clash = conn.execute(
            "SELECT sequence FROM surtitle_cues WHERE revision_id = ?"
            " AND ((sequence < ? AND offset_seconds > ?)"
            "      OR (sequence > ? AND offset_seconds < ?)) LIMIT 1",
            (revision["id"], sequence, offset_seconds, sequence, offset_seconds),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"cue {sequence} at {offset_seconds}s is out of order with"
                f" cue {clash['sequence']}",
                code="cue_out_of_order",
            )
        cursor = conn.execute(
            "INSERT INTO surtitle_cues (revision_id, sequence, act_number, scene_number,"
            " offset_seconds, duration_seconds, speaker, text)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                revision["id"],
                sequence,
                act_number,
                scene_number,
                offset_seconds,
                duration_seconds,
                clean_text(speaker, "speaker", max_length=80, allow_empty=True),
                cue_text,
            ),
        )
        audit.record(
            conn,
            actor,
            "surtitle.cue_add",
            "surtitle_cue",
            int(cursor.lastrowid or 0),
            {"script": code, "revision": revision_number, "sequence": sequence},
        )
    return get_cue(conn, production_code, code, revision_number, sequence)


def get_cue(
    conn: sqlite3.Connection,
    production_code: str,
    code: str,
    revision_number: int,
    sequence: int,
) -> dict[str, Any]:
    """One cue with its reading speed."""
    revision = _revision_row(conn, production_code, code, revision_number)
    row = conn.execute(
        "SELECT * FROM surtitle_cues WHERE revision_id = ? AND sequence = ?",
        (revision["id"], sequence),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"cue {sequence} not found", code="cue_not_found")
    return _cue_view(dict(row))


def list_cues(
    conn: sqlite3.Connection,
    production_code: str,
    code: str,
    revision_number: int,
    *,
    over_speed_only: bool = False,
) -> list[dict[str, Any]]:
    """Cues of a revision in sequence order, optionally only the fast ones."""
    revision = _revision_row(conn, production_code, code, revision_number)
    rows = conn.execute(
        "SELECT * FROM surtitle_cues WHERE revision_id = ? ORDER BY sequence",
        (revision["id"],),
    ).fetchall()
    views = [_cue_view(row) for row in rows_list(rows)]
    if over_speed_only:
        views = [view for view in views if view["over_speed"]]
    return views


def remove_cue(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    revision_number: int,
    sequence: int,
) -> dict[str, Any]:
    """Remove a cue from an editable revision."""
    with mutate(conn):
        _editable_revision(conn, production_code, code, revision_number)
        cue = get_cue(conn, production_code, code, revision_number, sequence)
        conn.execute("DELETE FROM surtitle_cues WHERE id = ?", (cue["id"],))
        audit.record(
            conn,
            actor,
            "surtitle.cue_remove",
            "surtitle_cue",
            int(cue["id"]),
            {"script": code, "revision": revision_number, "sequence": sequence},
        )
    return {"removed": sequence, "revision": revision_number, "script_code": code}


# ------------------------------------------------------------- translations


def _translation_view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    view["late"] = bool(
        row.get("delivered_on") and str(row["delivered_on"]) > str(row["deadline_on"])
    )
    return view


def assign_translation(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    code: str,
    revision_number: int,
    *,
    translator: str,
    fee_cents: int,
    deadline_on: str,
) -> dict[str, Any]:
    """Commission translation of a draft revision for a fixed fee."""
    with mutate(conn):
        revision = _revision_row(conn, production_code, code, revision_number)
        if revision["status"] not in ("draft", "in_review"):
            raise StateError(
                f"revision {revision_number} is {revision['status']}; translation is closed",
                code="revision_immutable",
            )
        person = people.get_person(conn, translator)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        bounded_int(fee_cents, "fee_cents", minimum=0, maximum=100_000_000)
        deadline = parse_date(deadline_on, "deadline_on")
        live = conn.execute(
            "SELECT id FROM surtitle_translations WHERE revision_id = ?"
            " AND status IN ('assigned', 'delivered')",
            (revision["id"],),
        ).fetchone()
        if live:
            raise ConflictError(
                "this revision already has a live translation assignment",
                code="translation_exists",
            )
        cursor = conn.execute(
            "INSERT INTO surtitle_translations (revision_id, translator_id, fee_cents,"
            " deadline_on) VALUES (?, ?, ?, ?)",
            (revision["id"], person["id"], fee_cents, deadline.isoformat()),
        )
        translation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "surtitle.translation_assign",
            "surtitle_translation",
            translation_id,
            {"translator": person["code"], "fee_cents": fee_cents},
        )
    return get_translation(conn, translation_id)


def get_translation(conn: sqlite3.Connection, translation_id: int) -> dict[str, Any]:
    """One translation assignment with its late flag."""
    row = conn.execute(
        "SELECT t.*, p.code AS translator_code, a.code AS accepted_by_code,"
        " s.code AS script_code, s.language, pr.code AS production_code,"
        " r.revision_number FROM surtitle_translations t"
        " JOIN people p ON p.id = t.translator_id"
        " LEFT JOIN people a ON a.id = t.accepted_by_id"
        " JOIN surtitle_revisions r ON r.id = t.revision_id"
        " JOIN surtitle_scripts s ON s.id = r.script_id"
        " JOIN productions pr ON pr.id = s.production_id WHERE t.id = ?",
        (translation_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"translation {translation_id} not found", code="translation_not_found")
    return _translation_view(dict(row))


def list_translations(
    conn: sqlite3.Connection,
    production_code: str | None = None,
    *,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Translation assignments, optionally for one production."""
    query = (
        "SELECT t.id FROM surtitle_translations t"
        " JOIN surtitle_revisions r ON r.id = t.revision_id"
        " JOIN surtitle_scripts s ON s.id = r.script_id"
        " JOIN productions pr ON pr.id = s.production_id WHERE 1 = 1"
    )
    params: list[Any] = []
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        query += " AND pr.id = ?"
        params.append(production["id"])
    if status is not None:
        query += " AND t.status = ?"
        params.append(_choice(status, TRANSLATION_STATUSES, "status"))
    query += " ORDER BY t.deadline_on, t.id"
    return [get_translation(conn, int(row["id"])) for row in conn.execute(query, params)]


def deliver_translation(
    conn: sqlite3.Connection, actor: str, translation_id: int, *, delivered_on: str
) -> dict[str, Any]:
    """Record delivery; the late flag is computed against the deadline."""
    with mutate(conn):
        translation = get_translation(conn, translation_id)
        if translation["status"] != "assigned":
            raise StateError(
                f"translation {translation_id} is {translation['status']}, not assigned",
                code="bad_transition",
            )
        when = parse_date(delivered_on, "delivered_on")
        conn.execute(
            "UPDATE surtitle_translations SET status = 'delivered', delivered_on = ?"
            " WHERE id = ?",
            (when.isoformat(), translation_id),
        )
        audit.record(
            conn,
            actor,
            "surtitle.translation_deliver",
            "surtitle_translation",
            translation_id,
            {
                "delivered_on": when.isoformat(),
                "late": when.isoformat() > translation["deadline_on"],
            },
        )
    return get_translation(conn, translation_id)


def accept_translation(
    conn: sqlite3.Connection, actor: str, translation_id: int, *, accepted_by: str
) -> dict[str, Any]:
    """Accept a delivered translation; never by its own translator."""
    with mutate(conn):
        translation = get_translation(conn, translation_id)
        if translation["status"] != "delivered":
            raise StateError(
                f"translation {translation_id} is {translation['status']}, not delivered",
                code="bad_transition",
            )
        person = people.get_person(conn, accepted_by)
        if int(person["id"]) == int(translation["translator_id"]):
            raise StateError(
                "the translator cannot accept their own delivery", code="separation_of_duties"
            )
        conn.execute(
            "UPDATE surtitle_translations SET status = 'accepted', accepted_by_id = ?"
            " WHERE id = ?",
            (person["id"], translation_id),
        )
        audit.record(
            conn,
            actor,
            "surtitle.translation_accept",
            "surtitle_translation",
            translation_id,
            {"accepted_by": person["code"]},
        )
    return get_translation(conn, translation_id)


def cancel_translation(conn: sqlite3.Connection, actor: str, translation_id: int) -> dict[str, Any]:
    """Cancel a live translation assignment so the work can be re-let."""
    with mutate(conn):
        translation = get_translation(conn, translation_id)
        if translation["status"] not in ("assigned", "delivered"):
            raise StateError(
                f"translation {translation_id} is {translation['status']} and cannot cancel",
                code="bad_transition",
            )
        conn.execute(
            "UPDATE surtitle_translations SET status = 'cancelled' WHERE id = ?",
            (translation_id,),
        )
        audit.record(
            conn, actor, "surtitle.translation_cancel", "surtitle_translation", translation_id, {}
        )
    return get_translation(conn, translation_id)


# ------------------------------------------------------------------- boards


def _board_row(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT b.*, v.code AS venue_code, st.code AS stage_code"
        " FROM surtitle_boards b JOIN venues v ON v.id = b.venue_id"
        " LEFT JOIN stages st ON st.id = b.stage_id"
        " WHERE b.venue_id = ? AND b.code = ?",
        (venue["id"], clean_code(code, "board code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"board {code} not found at venue {venue_code}", code="board_not_found")
    return dict(row)


def add_board(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    *,
    code: str,
    name: str,
    kind: str = "led",
    lines: int = 2,
    chars_per_line: int = 42,
    stage_code: str = "",
) -> dict[str, Any]:
    """Register display hardware at a venue, optionally fixed to a stage."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        board_code = clean_code(code, "board code")
        _choice(kind, BOARD_KINDS, "kind")
        bounded_int(lines, "lines", minimum=1, maximum=8)
        bounded_int(chars_per_line, "chars_per_line", minimum=10, maximum=200)
        stage_id: int | None = None
        if stage_code:
            stage_id = int(venues.get_stage(conn, venue_code, stage_code)["id"])
        if conn.execute(
            "SELECT id FROM surtitle_boards WHERE venue_id = ? AND code = ?",
            (venue["id"], board_code),
        ).fetchone():
            raise ConflictError(f"board {board_code} already exists", code="board_exists")
        cursor = conn.execute(
            "INSERT INTO surtitle_boards (venue_id, stage_id, code, name, kind, lines,"
            " chars_per_line) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                stage_id,
                board_code,
                clean_text(name, "name"),
                kind,
                lines,
                chars_per_line,
            ),
        )
        audit.record(
            conn,
            actor,
            "surtitle.board_add",
            "surtitle_board",
            int(cursor.lastrowid or 0),
            {"venue": venue["code"], "code": board_code, "kind": kind},
        )
    return get_board(conn, venue_code, board_code)


def get_board(conn: sqlite3.Connection, venue_code: str, code: str) -> dict[str, Any]:
    """One board with venue/stage codes resolved."""
    return _board_row(conn, venue_code, code)


def list_boards(
    conn: sqlite3.Connection, venue_code: str, *, status: str | None = None
) -> list[dict[str, Any]]:
    """Boards at a venue."""
    venue = venues.get_venue(conn, venue_code)
    query = (
        "SELECT b.*, v.code AS venue_code, st.code AS stage_code"
        " FROM surtitle_boards b JOIN venues v ON v.id = b.venue_id"
        " LEFT JOIN stages st ON st.id = b.stage_id WHERE b.venue_id = ?"
    )
    params: list[Any] = [venue["id"]]
    if status is not None:
        query += " AND b.status = ?"
        params.append(_choice(status, BOARD_STATUSES, "status"))
    query += " ORDER BY b.code"
    return rows_list(conn.execute(query, params).fetchall())


def set_board_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, code: str, status: str
) -> dict[str, Any]:
    """Move a board between active/maintenance/retired (retired is final)."""
    _choice(status, BOARD_STATUSES, "status")
    with mutate(conn):
        board = _board_row(conn, venue_code, code)
        if board["status"] == "retired":
            raise StateError(f"board {board['code']} is retired", code="board_retired")
        if board["status"] == status:
            raise StateError(f"board {board['code']} is already {status}", code="no_change")
        if status != "active":
            live = conn.execute(
                "SELECT COUNT(*) AS n FROM surtitle_assignments"
                " WHERE board_id = ? AND status = 'scheduled'",
                (board["id"],),
            ).fetchone()["n"]
            if live:
                raise StateError(
                    f"board {board['code']} still has {live} scheduled assignment(s)",
                    code="board_in_use",
                )
        conn.execute("UPDATE surtitle_boards SET status = ? WHERE id = ?", (status, board["id"]))
        audit.record(
            conn,
            actor,
            "surtitle.board_status",
            "surtitle_board",
            int(board["id"]),
            {"from": board["status"], "to": status},
        )
    return get_board(conn, venue_code, code)


def _wrapped_lines(text: str, chars_per_line: int) -> int:
    """Lines ``text`` needs wrapped at ``chars_per_line`` (word-aware)."""
    lines = 1
    column = 0
    for word in text.split():
        needed = len(word) if column == 0 else column + 1 + len(word)
        if needed <= chars_per_line:
            column = needed
        else:
            lines += 1
            column = len(word)
    return lines


def board_check(
    conn: sqlite3.Connection,
    venue_code: str,
    board_code: str,
    production_code: str,
    script_code: str,
    revision_number: int,
) -> dict[str, Any]:
    """Which cues of a revision overflow a board's lines or line width."""
    board = _board_row(conn, venue_code, board_code)
    cues = list_cues(conn, production_code, script_code, revision_number)
    overflow = []
    for cue in cues:
        needed = _wrapped_lines(str(cue["text"]), int(board["chars_per_line"]))
        longest = max((len(word) for word in str(cue["text"]).split()), default=0)
        if needed > int(board["lines"]) or longest > int(board["chars_per_line"]):
            overflow.append(
                {
                    "sequence": cue["sequence"],
                    "lines_needed": needed,
                    "longest_word": longest,
                    "text": cue["text"],
                }
            )
    return {
        "board_code": board["code"],
        "venue_code": board["venue_code"],
        "lines": board["lines"],
        "chars_per_line": board["chars_per_line"],
        "script_code": script_code.upper(),
        "revision": revision_number,
        "cues": len(cues),
        "overflow_cues": len(overflow),
        "fits": not overflow,
        "overflow": overflow,
    }


# -------------------------------------------------------------- assignments


def _performance_window(performance: dict[str, Any]) -> tuple[datetime, datetime]:
    start = parse_datetime(str(performance["starts_at"]))
    return start, parse_datetime(str(performance["ends_at"]))


def _check_no_overlap(
    conn: sqlite3.Connection,
    *,
    column: str,
    entity_id: int,
    label: str,
    start: datetime,
    end: datetime,
) -> None:
    records.require_identifier(column, frozenset({"board_id", "operator_id"}), "column")
    rows = conn.execute(
        f"SELECT a.id, a.performance_id FROM surtitle_assignments a"
        f" WHERE a.{column} = ? AND a.status = 'scheduled'",
        (entity_id,),
    ).fetchall()
    for row in rows:
        other = boxoffice.get_performance(conn, int(row["performance_id"]))
        other_start, other_end = _performance_window(other)
        if start < other_end and other_start < end:
            raise ConflictError(
                f"{label} is already committed to performance"
                f" #{row['performance_id']} ({other['starts_at']})",
                code="assignment_overlap",
            )


def assign_performance(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    production_code: str,
    script_code: str,
    revision_number: int,
    *,
    venue_code: str,
    board_code: str,
    operator: str,
) -> dict[str, Any]:
    """Bind a locked revision, board and operator to one performance."""
    with mutate(conn):
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] in ("cancelled", "postponed", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_not_schedulable",
            )
        revision = _revision_row(conn, production_code, script_code, revision_number)
        script = revision["script"]
        if int(script["production_id"]) != int(performance["production_id"]):
            raise ValidationError(
                "script belongs to a different production than the performance",
                code="production_mismatch",
            )
        if script["status"] == "archived":
            raise StateError(f"script {script['code']} is archived", code="script_archived")
        if revision["status"] != "locked":
            raise StateError(
                f"revision {revision_number} is {revision['status']}; only a locked"
                " revision can run a performance",
                code="revision_not_locked",
            )
        board = _board_row(conn, venue_code, board_code)
        if str(board["venue_code"]) != str(performance["venue_code"]):
            raise ValidationError(
                f"board {board['code']} is at {board['venue_code']}, not"
                f" {performance['venue_code']}",
                code="board_venue_mismatch",
            )
        if board["stage_id"] is not None and int(board["stage_id"]) != int(performance["stage_id"]):
            raise ValidationError(
                f"board {board['code']} is fixed to stage {board['stage_code']}",
                code="board_stage_mismatch",
            )
        if board["status"] != "active":
            raise StateError(f"board {board['code']} is {board['status']}", code="board_not_active")
        person = people.get_person(conn, operator)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        check = board_check(
            conn, venue_code, board_code, production_code, script_code, revision_number
        )
        if not check["fits"]:
            first = check["overflow"][0]
            raise ConflictError(
                f"{check['overflow_cues']} cue(s) overflow board {board['code']}"
                f" (first: cue {first['sequence']} needs {first['lines_needed']} lines)",
                code="board_overflow",
            )
        start, end = _performance_window(performance)
        duplicate = conn.execute(
            "SELECT a.id FROM surtitle_assignments a"
            " JOIN surtitle_scripts s ON s.id = a.script_id"
            " WHERE a.performance_id = ? AND a.status = 'scheduled'"
            " AND s.language = ? AND s.kind = ?",
            (performance_id, script["language"], script["kind"]),
        ).fetchone()
        if duplicate:
            raise ConflictError(
                f"performance #{performance_id} already has a {script['language']}"
                f" {script['kind']} assignment",
                code="assignment_language_exists",
            )
        _check_no_overlap(
            conn,
            column="operator_id",
            entity_id=int(person["id"]),
            label=f"operator {person['code']}",
            start=start,
            end=end,
        )
        _check_no_overlap(
            conn,
            column="board_id",
            entity_id=int(board["id"]),
            label=f"board {board['code']}",
            start=start,
            end=end,
        )
        cursor = conn.execute(
            "INSERT INTO surtitle_assignments (performance_id, script_id, revision_id,"
            " board_id, operator_id) VALUES (?, ?, ?, ?, ?)",
            (performance_id, script["id"], revision["id"], board["id"], person["id"]),
        )
        assignment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "surtitle.assignment_add",
            "surtitle_assignment",
            assignment_id,
            {
                "performance": performance_id,
                "script": script["code"],
                "revision": revision_number,
                "board": board["code"],
                "operator": person["code"],
            },
        )
    return get_assignment(conn, assignment_id)


def get_assignment(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    """One performance assignment with all codes resolved."""
    row = conn.execute(
        "SELECT a.*, s.code AS script_code, s.language, s.kind,"
        " r.revision_number, b.code AS board_code, v.code AS venue_code,"
        " p.code AS operator_code, pr.code AS production_code,"
        " pf.starts_at AS performance_starts_at"
        " FROM surtitle_assignments a"
        " JOIN surtitle_scripts s ON s.id = a.script_id"
        " JOIN surtitle_revisions r ON r.id = a.revision_id"
        " JOIN surtitle_boards b ON b.id = a.board_id"
        " JOIN venues v ON v.id = b.venue_id"
        " JOIN people p ON p.id = a.operator_id"
        " JOIN performances pf ON pf.id = a.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id WHERE a.id = ?",
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"assignment {assignment_id} not found", code="assignment_not_found")
    return dict(row)


def list_assignments(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Assignments, optionally for one performance."""
    query = "SELECT id FROM surtitle_assignments WHERE 1 = 1"
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        query += " AND performance_id = ?"
        params.append(performance_id)
    if status is not None:
        query += " AND status = ?"
        params.append(_choice(status, ASSIGNMENT_STATUSES, "status"))
    query += " ORDER BY id"
    return [get_assignment(conn, int(row["id"])) for row in conn.execute(query, params)]


def cancel_assignment(
    conn: sqlite3.Connection, actor: str, assignment_id: int, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled assignment, freeing board and operator."""
    with mutate(conn):
        assignment = get_assignment(conn, assignment_id)
        if assignment["status"] != "scheduled":
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}", code="bad_transition"
            )
        conn.execute(
            "UPDATE surtitle_assignments SET status = 'cancelled', cancel_reason = ?"
            " WHERE id = ?",
            (clean_text(reason, "reason", max_length=300), assignment_id),
        )
        audit.record(
            conn,
            actor,
            "surtitle.assignment_cancel",
            "surtitle_assignment",
            assignment_id,
            {"reason": reason},
        )
    return get_assignment(conn, assignment_id)


# --------------------------------------------------------------------- runs


def _run_row(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, a.performance_id, a.revision_id, s.code AS script_code,"
        " s.language, s.kind, p.code AS operator_code,"
        " (SELECT COUNT(*) FROM surtitle_cues c WHERE c.revision_id = a.revision_id)"
        " AS total_cues,"
        " (SELECT COUNT(*) FROM surtitle_incidents i WHERE i.run_id = r.id)"
        " AS incidents"
        " FROM surtitle_runs r"
        " JOIN surtitle_assignments a ON a.id = r.assignment_id"
        " JOIN surtitle_scripts s ON s.id = a.script_id"
        " JOIN people p ON p.id = a.operator_id WHERE r.id = ?",
        (run_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"run {run_id} not found", code="run_not_found")
    return dict(row)


def start_run(
    conn: sqlite3.Connection, actor: str, assignment_id: int, *, started_at: str
) -> dict[str, Any]:
    """Start operating an assignment at curtain."""
    with mutate(conn):
        assignment = get_assignment(conn, assignment_id)
        if assignment["status"] != "scheduled":
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}", code="bad_transition"
            )
        when = parse_datetime(started_at, "started_at")
        if conn.execute(
            "SELECT id FROM surtitle_runs WHERE assignment_id = ?", (assignment_id,)
        ).fetchone():
            raise ConflictError(f"assignment {assignment_id} already has a run", code="run_exists")
        cursor = conn.execute(
            "INSERT INTO surtitle_runs (assignment_id, started_at) VALUES (?, ?)",
            (assignment_id, format_datetime(when)),
        )
        run_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "surtitle.run_start",
            "surtitle_run",
            run_id,
            {"assignment": assignment_id},
        )
    return get_run(conn, run_id)


def get_run(conn: sqlite3.Connection, run_id: int) -> dict[str, Any]:
    """One run with cue totals and its incidents."""
    run = _run_row(conn, run_id)
    run["incident_rows"] = rows_list(
        conn.execute(
            "SELECT * FROM surtitle_incidents WHERE run_id = ? ORDER BY id", (run_id,)
        ).fetchall()
    )
    total = int(run["total_cues"])
    run["completion_percent"] = (
        round(100.0 * int(run["cues_advanced"]) / total, 1) if total else 0.0
    )
    return run


def list_runs(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Runs, newest first."""
    query = "SELECT id FROM surtitle_runs WHERE 1 = 1"
    params: list[Any] = []
    if status is not None:
        query += " AND status = ?"
        params.append(_choice(status, RUN_STATUSES, "status"))
    query += " ORDER BY id DESC"
    return [get_run(conn, int(row["id"])) for row in conn.execute(query, params)]


def advance_run(
    conn: sqlite3.Connection, actor: str, run_id: int, *, cues_advanced: int
) -> dict[str, Any]:
    """Record how far the operator has advanced (never backwards)."""
    with mutate(conn):
        run = _run_row(conn, run_id)
        if run["status"] != "running":
            raise StateError(f"run {run_id} is {run['status']}", code="bad_transition")
        bounded_int(cues_advanced, "cues_advanced", minimum=0, maximum=100_000)
        if cues_advanced < int(run["cues_advanced"]):
            raise ValidationError("cues_advanced cannot go backwards", code="cues_backwards")
        if cues_advanced > int(run["total_cues"]):
            raise ValidationError(
                f"revision has only {run['total_cues']} cues", code="cues_beyond_script"
            )
        conn.execute(
            "UPDATE surtitle_runs SET cues_advanced = ? WHERE id = ?",
            (cues_advanced, run_id),
        )
        audit.record(
            conn,
            actor,
            "surtitle.run_advance",
            "surtitle_run",
            run_id,
            {"cues_advanced": cues_advanced},
        )
    return get_run(conn, run_id)


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    run_id: int,
    *,
    kind: str,
    detail: str,
    severity: str = "minor",
    at_offset_seconds: int = 0,
    resolved: bool = False,
) -> dict[str, Any]:
    """Log a show incident against a run."""
    with mutate(conn):
        run = _run_row(conn, run_id)
        _choice(kind, INCIDENT_KINDS, "kind")
        _choice(severity, SEVERITIES, "severity")
        bounded_int(at_offset_seconds, "at_offset_seconds", minimum=0, maximum=24 * 3600)
        cursor = conn.execute(
            "INSERT INTO surtitle_incidents (run_id, kind, severity, at_offset_seconds,"
            " detail, resolved) VALUES (?, ?, ?, ?, ?, ?)",
            (
                run_id,
                kind,
                severity,
                at_offset_seconds,
                clean_text(detail, "detail", max_length=500),
                int(resolved),
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "surtitle.incident_add",
            "surtitle_incident",
            incident_id,
            {"run": run_id, "kind": kind, "severity": severity},
        )
    row = conn.execute("SELECT * FROM surtitle_incidents WHERE id = ?", (incident_id,)).fetchone()
    result = dict(row)
    result["run_status"] = run["status"]
    return result


def finish_run(
    conn: sqlite3.Connection,
    actor: str,
    run_id: int,
    *,
    ended_at: str,
    status: str = "completed",
    note: str = "",
) -> dict[str, Any]:
    """Finish a run; completing short of the last cue needs a note."""
    _choice(status, ("completed", "abandoned"), "status")
    with mutate(conn):
        run = _run_row(conn, run_id)
        if run["status"] != "running":
            raise StateError(f"run {run_id} is {run['status']}", code="bad_transition")
        when = parse_datetime(ended_at, "ended_at")
        if format_datetime(when) < str(run["started_at"]):
            raise ValidationError("ended_at is before started_at", code="bad_date_range")
        finish_note = clean_text(note, "note", max_length=500, allow_empty=True)
        if (
            status == "completed"
            and int(run["cues_advanced"]) < int(run["total_cues"])
            and not finish_note
        ):
            raise ValidationError(
                "completing short of the final cue needs a note",
                code="finish_note_required",
            )
        if status == "abandoned" and not finish_note:
            raise ValidationError("abandoning a run needs a note", code="finish_note_required")
        conn.execute(
            "UPDATE surtitle_runs SET status = ?, ended_at = ?, finish_note = ?" " WHERE id = ?",
            (status, format_datetime(when), finish_note, run_id),
        )
        if status == "completed":
            conn.execute(
                "UPDATE surtitle_assignments SET status = 'completed' WHERE id = ?",
                (run["assignment_id"],),
            )
        audit.record(
            conn,
            actor,
            "surtitle.run_finish",
            "surtitle_run",
            run_id,
            {"status": status, "cues_advanced": run["cues_advanced"]},
        )
    return get_run(conn, run_id)


# ------------------------------------------------------------------ reports


def readiness_report(conn: sqlite3.Connection, *, as_of: str, days: int = 14) -> dict[str, Any]:
    """Upcoming performances whose access provision is not show-ready.

    For every scheduled performance inside the window whose production
    has active scripts, each script needs a locked revision and a live
    assignment (which in turn guarantees an active board and operator).
    """
    start = parse_datetime(as_of, "as_of")
    bounded_int(days, "days", minimum=1, maximum=365)
    horizon = start + timedelta(days=days)
    performances = conn.execute(
        "SELECT pf.id, pf.starts_at, pr.code AS production_code, pr.id AS production_id"
        " FROM performances pf JOIN productions pr ON pr.id = pf.production_id"
        " WHERE pf.status IN ('scheduled', 'on_sale')"
        " AND pf.starts_at >= ? AND pf.starts_at < ? ORDER BY pf.starts_at",
        (format_datetime(start), format_datetime(horizon)),
    ).fetchall()
    problems: list[dict[str, Any]] = []
    checked = 0
    ready = 0
    for performance in performances:
        scripts = conn.execute(
            "SELECT * FROM surtitle_scripts WHERE production_id = ? AND status = 'active'",
            (performance["production_id"],),
        ).fetchall()
        if not scripts:
            continue
        checked += 1
        performance_ready = True
        for script in scripts:
            locked = conn.execute(
                "SELECT id FROM surtitle_revisions WHERE script_id = ?" " AND status = 'locked'",
                (script["id"],),
            ).fetchone()
            assignment = conn.execute(
                "SELECT a.id, b.status AS board_status FROM surtitle_assignments a"
                " JOIN surtitle_boards b ON b.id = a.board_id"
                " WHERE a.performance_id = ? AND a.script_id = ?"
                " AND a.status = 'scheduled'",
                (performance["id"], script["id"]),
            ).fetchone()
            missing = []
            if locked is None:
                missing.append("locked_revision")
            if assignment is None:
                missing.append("assignment")
                missing.append("operator")
                missing.append("board")
            elif assignment["board_status"] != "active":
                missing.append("active_board")
            if missing:
                performance_ready = False
                problems.append(
                    {
                        "performance_id": int(performance["id"]),
                        "production_code": performance["production_code"],
                        "starts_at": performance["starts_at"],
                        "script_code": script["code"],
                        "language": script["language"],
                        "kind": script["kind"],
                        "missing": missing,
                    }
                )
        if performance_ready:
            ready += 1
    return {
        "as_of": format_datetime(start),
        "days": days,
        "performances_checked": checked,
        "ready": ready,
        "not_ready": checked - ready,
        "problems": problems,
    }


def coverage_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Per-script completeness and readability against the runtime."""
    production = productions.get_production(conn, production_code)
    runtime_seconds = int(production["runtime_minutes"]) * 60
    scripts = []
    for script in list_scripts(conn, production_code):
        revisions = list_revisions(conn, production_code, str(script["code"]))
        current = None
        for revision in revisions:
            if revision["status"] == "locked":
                current = revision
        if current is None and revisions:
            current = revisions[-1]
        entry: dict[str, Any] = {
            "script_code": script["code"],
            "language": script["language"],
            "kind": script["kind"],
            "status": script["status"],
            "locked_revision": script["locked_revision"],
            "revision": current["revision_number"] if current else None,
            "revision_status": current["status"] if current else None,
            "cues": current["cues"] if current else 0,
            "over_speed_cues": current["over_speed_cues"] if current else 0,
            "avg_chars_per_second": current["avg_chars_per_second"] if current else 0.0,
            "max_chars_per_second": current["max_chars_per_second"] if current else 0.0,
            "last_offset_seconds": current["last_offset_seconds"] if current else 0,
            "runtime_coverage_percent": (
                round(100.0 * int(current["last_offset_seconds"]) / runtime_seconds, 1)
                if current and runtime_seconds
                else 0.0
            ),
        }
        scripts.append(entry)
    return {
        "production_code": production["code"],
        "runtime_minutes": production["runtime_minutes"],
        "scripts": scripts,
        "languages": sorted({str(entry["language"]) for entry in scripts}),
        "locked_scripts": sum(1 for entry in scripts if entry["locked_revision"]),
    }


def fees_report(conn: sqlite3.Connection, production_code: str | None = None) -> dict[str, Any]:
    """Translation spend, lateness and outstanding work."""
    translations = list_translations(conn, production_code)
    by_status: dict[str, dict[str, int]] = {}
    by_translator: dict[str, dict[str, int]] = {}
    for item in translations:
        bucket = by_status.setdefault(str(item["status"]), {"count": 0, "fee_cents": 0})
        bucket["count"] += 1
        bucket["fee_cents"] += int(item["fee_cents"])
        person = by_translator.setdefault(
            str(item["translator_code"]),
            {"assignments": 0, "fee_cents": 0, "late": 0, "accepted": 0},
        )
        person["assignments"] += 1
        if item["status"] != "cancelled":
            person["fee_cents"] += int(item["fee_cents"])
        if item["late"]:
            person["late"] += 1
        if item["status"] == "accepted":
            person["accepted"] += 1
    return {
        "production_code": production_code.upper() if production_code else None,
        "translations": len(translations),
        "accepted_fee_cents": by_status.get("accepted", {}).get("fee_cents", 0),
        "outstanding_fee_cents": sum(
            bucket["fee_cents"]
            for status, bucket in by_status.items()
            if status in ("assigned", "delivered")
        ),
        "late_deliveries": sum(1 for item in translations if item["late"]),
        "by_status": by_status,
        "by_translator": [
            {"translator_code": code, **values} for code, values in sorted(by_translator.items())
        ],
    }


def incident_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Incident totals by kind and severity across all runs."""
    by_kind = {
        str(row["kind"]): int(row["n"])
        for row in conn.execute(
            "SELECT kind, COUNT(*) AS n FROM surtitle_incidents GROUP BY kind"
        ).fetchall()
    }
    by_severity = {
        str(row["severity"]): int(row["n"])
        for row in conn.execute(
            "SELECT severity, COUNT(*) AS n FROM surtitle_incidents GROUP BY severity"
        ).fetchall()
    }
    unresolved = int(
        conn.execute("SELECT COUNT(*) AS n FROM surtitle_incidents WHERE resolved = 0").fetchone()[
            "n"
        ]
    )
    return {
        "incidents": sum(by_kind.values()),
        "unresolved": unresolved,
        "by_kind": by_kind,
        "by_severity": by_severity,
        "runs": int(conn.execute("SELECT COUNT(*) AS n FROM surtitle_runs").fetchone()["n"]),
    }
