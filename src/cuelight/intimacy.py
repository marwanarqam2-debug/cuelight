"""Intimacy coordination: scenes, consent, boundaries, riders, garments.

This module is the intimacy coordinator's desk for a production: which
moments of staged intimacy exist, who takes part in them, what each
participant has consented to and where their boundaries sit, how the
moment is choreographed step by step, and the paper trail -- riders,
closed rehearsals, check-ins and incidents -- that keeps the work
safe and revocable.

Rules are enforced, not merely recorded:

* a **scene** walks ``draft -> assessed -> choreographed ->
  approved`` with no skipping, and may be retired from any of those
  states. Assessment needs a coordinator and at least one
  participant; choreography needs at least one step; approval runs
  the full readiness gate (below) and an approved scene is frozen
  for participant/step/coordinator edits until it is retired or
  drops back;
* the **coordinator** is an active person and may never be a
  participant of the same scene, in either direction. Participants
  are active people, named once per scene, and an understudy is
  neither the participant nor the coordinator;
* **consent** is per participant and revocable: ``pending`` may be
  consented or declined, ``consented`` may be withdrawn, and a
  withdrawal -- direct or via a ``withdrawn`` check-in -- drops an
  approved scene back to ``choreographed`` and clears the approver,
  because approval cannot stand on consent that no longer exists.
  Consent expires ``consent_valid_days`` after it was given (valid
  through that date); expired consent counts as no consent;
* **boundaries** are declared per person, production and contact
  category; the latest declaration governs. A choreography step
  whose contact category is ``not_allowed`` for any participant is
  refused outright, and ``ask_first`` steps are flagged as readiness
  warnings. A boundary tightened after steps exist blocks approval
  until the choreography changes;
* **steps** are numbered uniquely per scene; gaps may be stored
  while drafting but choreography and approval require the sequence
  contiguous from 1. Scenes of kind ``simulated_sex`` or with any
  nudity need at least one consent-checkpoint step to approve;
* **riders** are versioned per production and person. Signing one
  supersedes any previously signed rider for that pair, and a signed
  rider is required for every participant before a scene with nudity
  can be approved;
* **rehearsals** need an assessed (or later) scene. Room and
  coordinator are each refused double-booking against live
  rehearsals. In a closed rehearsal only participants, understudies,
  the coordinator and people explicitly marked essential may attend;
* **garments** (modesty garments, barriers, robes) are loaned from a
  counted stock: available is quantity less what is out or in the
  laundry, over-loans are refused, a return goes to the laundry and
  only a laundry-done garment is available again, and a lost garment
  permanently reduces the stock. A scene loan goes only to a
  currently consented participant of that scene. Money is integer
  cents throughout;
* **check-ins** are per participant: a ``concern`` blocks readiness
  until a later ``ok`` for the same person and scene, and a
  ``withdrawn`` check-in withdraws consent with the cascade above;
* **incidents** block approval while open or under review, are
  resolved only with a resolution by someone other than the
  reporter, and a critical incident drops an approved scene back to
  ``choreographed``.

Reports cover per-scene readiness (the exact approval gate), consent
expiries/declines/withdrawals, and a digest of scene states, scenes
not ready, open incidents by severity, garment stock out/in
laundry/lost with values, upcoming rehearsals and expiring consents.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate
from cuelight.department import active_person
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

SCENE_KINDS = (
    "kiss",
    "embrace",
    "simulated_sex",
    "nudity",
    "intimate_violence",
    "other",
)
NUDITY_LEVELS = ("none", "partial", "full")
SCENE_STATUSES = ("draft", "assessed", "choreographed", "approved", "retired")
CONSENT_STATUSES = ("pending", "consented", "declined", "withdrawn")
BOUNDARY_CATEGORIES = (
    "kissing",
    "touch_torso",
    "touch_legs",
    "touch_face",
    "nudity",
    "simulated_sex",
    "language",
    "other",
)
BOUNDARY_LEVELS = ("allowed", "ask_first", "not_allowed")
REHEARSAL_STATUSES = ("scheduled", "completed", "cancelled")
RIDER_STATUSES = ("draft", "signed", "superseded")
GARMENT_KINDS = ("modesty_garment", "barrier", "robe", "other")
GARMENT_STATUSES = ("active", "retired")
LAUNDRY_STATUSES = ("out", "in_laundry", "clean", "lost")
CHECKIN_KINDS = ("pre_show", "post_show", "rehearsal")
CHECKIN_STATUSES = ("ok", "concern", "withdrawn")
SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
DEFAULT_CONSENT_VALID_DAYS = 180
EXPIRY_WARNING_DAYS = 30


# ----------------------------------------------------------------- fetchers


def _scene_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, pr.title AS production_title,"
        " c.code AS coordinator_code, c.name AS coordinator_name"
        " FROM intimacy_scenes s JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people c ON c.id = s.coordinator_person_id WHERE s.code = ?",
        (clean_code(code, "scene code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"intimacy scene {code} not found", code="intimacy_scene_not_found")
    return dict(row)


def _rehearsal_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, s.code AS scene_code, s.title AS scene_title,"
        " s.production_id, pr.code AS production_code,"
        " s.coordinator_person_id, c.code AS coordinator_code"
        " FROM intimacy_rehearsals r JOIN intimacy_scenes s ON s.id = r.scene_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people c ON c.id = s.coordinator_person_id WHERE r.code = ?",
        (clean_code(code, "rehearsal code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"intimacy rehearsal {code} not found", code="intimacy_rehearsal_not_found"
        )
    return dict(row)


def _rider_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, pr.code AS production_code, p.code AS person_code,"
        " p.name AS person_name FROM intimacy_riders r"
        " JOIN productions pr ON pr.id = r.production_id"
        " JOIN people p ON p.id = r.person_id WHERE r.code = ?",
        (clean_code(code, "rider code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"intimacy rider {code} not found", code="intimacy_rider_not_found")
    return dict(row)


def _garment_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM intimacy_garments WHERE code = ?",
        (clean_code(code, "garment code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"intimacy garment {code} not found", code="intimacy_garment_not_found")
    return dict(row)


def _loan_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, g.code AS garment_code, g.name AS garment_name,"
        " g.unit_cost_cents, p.code AS person_code, p.name AS person_name,"
        " s.code AS scene_code FROM intimacy_garment_loans l"
        " JOIN intimacy_garments g ON g.id = l.garment_id"
        " JOIN people p ON p.id = l.person_id"
        " LEFT JOIN intimacy_scenes s ON s.id = l.scene_id WHERE l.code = ?",
        (clean_code(code, "loan code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"garment loan {code} not found", code="intimacy_loan_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, s.code AS scene_code, s.title AS scene_title,"
        " s.status AS scene_status, p.code AS reported_by_person_code"
        " FROM intimacy_incidents i JOIN intimacy_scenes s ON s.id = i.scene_id"
        " LEFT JOIN people p ON p.id = i.reported_by_person_id WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"intimacy incident {code} not found", code="intimacy_incident_not_found"
        )
    return dict(row)


def _boundary_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code FROM intimacy_boundaries b"
        " JOIN people p ON p.id = b.person_id"
        " JOIN productions pr ON pr.id = b.production_id WHERE b.code = ?",
        (clean_code(code, "boundary code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"intimacy boundary {code} not found", code="intimacy_boundary_not_found"
        )
    return dict(row)


def _checkin_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, s.code AS scene_code, p.code AS person_code,"
        " p.name AS person_name FROM intimacy_checkins k"
        " JOIN intimacy_scenes s ON s.id = k.scene_id"
        " JOIN people p ON p.id = k.person_id WHERE k.code = ?",
        (clean_code(code, "check-in code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"check-in {code} not found", code="intimacy_checkin_not_found")
    return dict(row)


def _live_production(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    return production


def _ensure_scene_editable(scene: dict[str, Any], what: str) -> None:
    """Approved and retired scenes refuse structural edits."""
    if scene["status"] == "approved":
        raise StateError(
            f"scene {scene['code']} is approved and frozen for {what}",
            code="intimacy_scene_frozen",
        )
    if scene["status"] == "retired":
        raise StateError(
            f"scene {scene['code']} is retired and cannot take {what}",
            code="intimacy_scene_retired",
        )


def _drop_approval(
    conn: sqlite3.Connection, actor: str, scene: dict[str, Any], reason: str
) -> bool:
    """Drop an approved scene to choreographed; call inside mutate()."""
    if scene["status"] != "approved":
        return False
    conn.execute(
        "UPDATE intimacy_scenes SET status = 'choreographed', approved_by = '' WHERE id = ?",
        (scene["id"],),
    )
    audit.record(
        conn,
        actor,
        "intimacy.scene_approval_dropped",
        "intimacy_scene",
        int(scene["id"]),
        {"code": scene["code"], "reason": reason},
    )
    return True


def _consent_expires_on(participant: dict[str, Any]) -> date | None:
    if not participant["consent_on"]:
        return None
    given = parse_date(str(participant["consent_on"]), "consent_on")
    return given + timedelta(days=int(participant["consent_valid_days"]))


def _effective_consent(participant: dict[str, Any], as_of: date) -> str:
    """Stored consent state with expiry applied as of a date."""
    status = str(participant["consent_status"])
    if status != "consented":
        return status
    expires = _consent_expires_on(participant)
    if expires is not None and expires < as_of:
        return "expired"
    return "consented"


def _participant_view(row: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
    view = dict(row)
    expires = _consent_expires_on(view)
    view["consent_expires_on"] = expires.isoformat() if expires else None
    view["effective_consent"] = _effective_consent(view, as_of or date.today())
    return view


def _participants(
    conn: sqlite3.Connection, scene_id: int, as_of: date | None = None
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ip.*, p.code AS person_code, p.name AS person_name,"
        " u.code AS understudy_code, u.name AS understudy_name,"
        " s.code AS scene_code, s.production_id, pr.code AS production_code"
        " FROM intimacy_participants ip"
        " JOIN people p ON p.id = ip.person_id"
        " LEFT JOIN people u ON u.id = ip.understudy_person_id"
        " JOIN intimacy_scenes s ON s.id = ip.scene_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " WHERE ip.scene_id = ? ORDER BY p.name, p.code",
        (scene_id,),
    ).fetchall()
    return [_participant_view(dict(row), as_of) for row in rows]


def _participant(
    conn: sqlite3.Connection, scene: dict[str, Any], person_code: str
) -> dict[str, Any]:
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT ip.*, p.code AS person_code, p.name AS person_name,"
        " u.code AS understudy_code, u.name AS understudy_name,"
        " s.code AS scene_code, s.production_id, pr.code AS production_code"
        " FROM intimacy_participants ip"
        " JOIN people p ON p.id = ip.person_id"
        " LEFT JOIN people u ON u.id = ip.understudy_person_id"
        " JOIN intimacy_scenes s ON s.id = ip.scene_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " WHERE ip.scene_id = ? AND ip.person_id = ?",
        (scene["id"], person["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} is not a participant of scene {scene['code']}",
            code="intimacy_participant_not_found",
        )
    return _participant_view(dict(row))


def _steps(conn: sqlite3.Connection, scene_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT st.*, s.code AS scene_code FROM intimacy_steps st"
        " JOIN intimacy_scenes s ON s.id = st.scene_id"
        " WHERE st.scene_id = ? ORDER BY st.sequence",
        (scene_id,),
    ).fetchall()
    result = []
    for row in rows:
        view = dict(row)
        view["consent_checkpoint"] = bool(view["consent_checkpoint"])
        result.append(view)
    return result


def _current_boundary(
    conn: sqlite3.Connection, person_id: int, production_id: int, category: str
) -> dict[str, Any] | None:
    """Latest declaration for one person/production/category, if any."""
    row = conn.execute(
        "SELECT b.*, p.code AS person_code, pr.code AS production_code"
        " FROM intimacy_boundaries b JOIN people p ON p.id = b.person_id"
        " JOIN productions pr ON pr.id = b.production_id"
        " WHERE b.person_id = ? AND b.production_id = ? AND b.category = ?"
        " ORDER BY b.declared_on DESC, b.id DESC LIMIT 1",
        (person_id, production_id, category),
    ).fetchone()
    return dict(row) if row is not None else None


def _signed_rider(
    conn: sqlite3.Connection, production_id: int, person_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM intimacy_riders WHERE production_id = ? AND person_id = ?"
        " AND status = 'signed' ORDER BY version DESC LIMIT 1",
        (production_id, person_id),
    ).fetchone()
    return dict(row) if row is not None else None


def _open_incidents(conn: sqlite3.Connection, scene_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT i.*, s.code AS scene_code FROM intimacy_incidents i"
        " JOIN intimacy_scenes s ON s.id = i.scene_id"
        " WHERE i.scene_id = ? AND i.status IN ('open', 'under_review')"
        " ORDER BY i.id",
        (scene_id,),
    ).fetchall()
    return [dict(row) for row in rows]


# ------------------------------------------------------------------- scenes


def add_scene(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    kind: str,
    act_scene: str = "",
    coordinator_code: str | None = None,
    nudity_level: str = "none",
    closed_rehearsal: bool = True,
    notes: str = "",
) -> dict[str, Any]:
    """Draft one intimacy scene for a production."""
    actor = require_actor(actor)
    scene_code = clean_code(code, "scene code")
    choice(kind, SCENE_KINDS, "kind")
    choice(nudity_level, NUDITY_LEVELS, "nudity_level")
    with mutate(conn):
        production = _live_production(conn, production_code)
        coordinator_id: int | None = None
        if coordinator_code is not None:
            coordinator_id = int(active_person(conn, coordinator_code, "coordinator")["id"])
        if conn.execute("SELECT id FROM intimacy_scenes WHERE code = ?", (scene_code,)).fetchone():
            raise ConflictError(
                f"intimacy scene {scene_code} already exists",
                code="intimacy_scene_exists",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_scenes (code, production_id, title, kind,"
            " act_scene, coordinator_person_id, nudity_level, closed_rehearsal,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                scene_code,
                production["id"],
                clean_text(title, "title", max_length=200),
                kind,
                clean_text(act_scene, "act_scene", max_length=80, allow_empty=True),
                coordinator_id,
                nudity_level,
                int(closed_rehearsal),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.scene_add",
            "intimacy_scene",
            int(cursor.lastrowid or 0),
            {"code": scene_code, "production": production["code"], "kind": kind},
        )
    return get_scene(conn, scene_code)


def get_scene(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One scene with participant/step counts and open incidents."""
    scene = _scene_record(conn, code)
    participants = _participants(conn, int(scene["id"]))
    steps = _steps(conn, int(scene["id"]))
    scene["closed_rehearsal"] = bool(scene["closed_rehearsal"])
    scene["participant_count"] = len(participants)
    scene["participants"] = participants
    scene["step_count"] = len(steps)
    scene["steps"] = steps
    scene["total_seconds"] = sum(int(step["duration_seconds"]) for step in steps)
    scene["consent_checkpoints"] = sum(1 for step in steps if step["consent_checkpoint"])
    scene["open_incident_count"] = len(_open_incidents(conn, int(scene["id"])))
    return scene


def list_scenes(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
    coordinator_code: str | None = None,
) -> list[dict[str, Any]]:
    """Scenes by production and title, optionally filtered."""
    if status is not None:
        choice(status, SCENE_STATUSES, "status")
    if kind is not None:
        choice(kind, SCENE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("s.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("s.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("s.kind = ?")
        params.append(kind)
    if coordinator_code is not None:
        clauses.append("s.coordinator_person_id = ?")
        params.append(people.get_person(conn, coordinator_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.code FROM intimacy_scenes s {where}"
        " ORDER BY s.production_id, s.title, s.code",
        params,
    ).fetchall()
    return [get_scene(conn, str(row["code"])) for row in rows]


def set_coordinator(
    conn: sqlite3.Connection, actor: str, scene_code: str, coordinator_code: str
) -> dict[str, Any]:
    """Assign (or replace) a scene's coordinator; never a participant."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        _ensure_scene_editable(scene, "coordinator changes")
        coordinator = active_person(conn, coordinator_code, "coordinator")
        if scene["coordinator_person_id"] == coordinator["id"]:
            raise StateError(
                f"{coordinator['code']} already coordinates {scene['code']}", code="no_change"
            )
        clash = conn.execute(
            "SELECT id FROM intimacy_participants WHERE scene_id = ? AND person_id = ?",
            (scene["id"], coordinator["id"]),
        ).fetchone()
        if clash is not None:
            raise StateError(
                f"coordinator {coordinator['code']} is a participant of {scene['code']}",
                code="intimacy_coordinator_is_participant",
            )
        conn.execute(
            "UPDATE intimacy_scenes SET coordinator_person_id = ? WHERE id = ?",
            (coordinator["id"], scene["id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.scene_coordinator",
            "intimacy_scene",
            int(scene["id"]),
            {"code": scene["code"], "coordinator": coordinator["code"]},
        )
    return get_scene(conn, scene_code)


def assess_scene(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Assess a draft scene; needs a coordinator and a participant."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, code)
        if scene["status"] != "draft":
            raise StateError(
                f"scene {scene['code']} is {scene['status']} and cannot be assessed",
                code="bad_intimacy_transition",
            )
        if scene["coordinator_person_id"] is None:
            raise StateError(
                f"scene {scene['code']} has no coordinator assigned",
                code="intimacy_no_coordinator",
            )
        if not _participants(conn, int(scene["id"])):
            raise StateError(
                f"scene {scene['code']} has no participants to assess",
                code="intimacy_no_participants",
            )
        conn.execute("UPDATE intimacy_scenes SET status = 'assessed' WHERE id = ?", (scene["id"],))
        audit.record(
            conn,
            actor,
            "intimacy.scene_assess",
            "intimacy_scene",
            int(scene["id"]),
            {"code": scene["code"]},
        )
    return get_scene(conn, code)


def _sequence_problem(steps: list[dict[str, Any]]) -> str | None:
    """Describe a step-numbering gap, or None when contiguous from 1."""
    sequences = [int(step["sequence"]) for step in steps]
    if not sequences:
        return "no choreography steps recorded"
    expected = list(range(1, len(sequences) + 1))
    if sequences != expected:
        return f"step sequences {sequences} are not contiguous from 1"
    return None


def choreograph_scene(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Mark an assessed scene choreographed; steps must be contiguous."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, code)
        if scene["status"] != "assessed":
            raise StateError(
                f"scene {scene['code']} is {scene['status']} and cannot be choreographed",
                code="bad_intimacy_transition",
            )
        problem = _sequence_problem(_steps(conn, int(scene["id"])))
        if problem is not None:
            raise StateError(
                f"scene {scene['code']} cannot be choreographed: {problem}",
                code="intimacy_steps_incomplete",
            )
        conn.execute(
            "UPDATE intimacy_scenes SET status = 'choreographed' WHERE id = ?",
            (scene["id"],),
        )
        audit.record(
            conn,
            actor,
            "intimacy.scene_choreograph",
            "intimacy_scene",
            int(scene["id"]),
            {"code": scene["code"]},
        )
    return get_scene(conn, code)


def approve_scene(
    conn: sqlite3.Connection, actor: str, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """Approve a choreographed scene through the readiness gate."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, code)
        if scene["status"] != "choreographed":
            raise StateError(
                f"scene {scene['code']} is {scene['status']} and cannot be approved",
                code="bad_intimacy_transition",
            )
        day = parse_date(as_of, "as_of") if as_of else date.today()
        gate = _readiness(conn, scene, day)
        if gate["blockers"]:
            raise StateError(
                f"scene {scene['code']} is not ready to approve: "
                + "; ".join(str(blocker) for blocker in gate["blockers"]),
                code="intimacy_not_ready",
            )
        conn.execute(
            "UPDATE intimacy_scenes SET status = 'approved', approved_by = ? WHERE id = ?",
            (actor, scene["id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.scene_approve",
            "intimacy_scene",
            int(scene["id"]),
            {"code": scene["code"], "as_of": day.isoformat()},
        )
    return get_scene(conn, code)


def retire_scene(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a scene from any live state."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, code)
        if scene["status"] == "retired":
            raise StateError(f"scene {scene['code']} is already retired", code="no_change")
        conn.execute("UPDATE intimacy_scenes SET status = 'retired' WHERE id = ?", (scene["id"],))
        audit.record(
            conn,
            actor,
            "intimacy.scene_retire",
            "intimacy_scene",
            int(scene["id"]),
            {"code": scene["code"], "from": scene["status"]},
        )
    return get_scene(conn, code)


# -------------------------------------------------------------- participants


def add_participant(
    conn: sqlite3.Connection,
    actor: str,
    scene_code: str,
    person_code: str,
    *,
    role_name: str = "",
    consent_valid_days: int = DEFAULT_CONSENT_VALID_DAYS,
    boundaries: str = "",
    understudy_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Name one participant of a scene, consent still pending."""
    actor = require_actor(actor)
    bounded_int(consent_valid_days, "consent_valid_days", minimum=1, maximum=730)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        _ensure_scene_editable(scene, "participant edits")
        person = active_person(conn, person_code, "participant")
        if scene["coordinator_person_id"] == person["id"]:
            raise StateError(
                f"coordinator {person['code']} cannot participate in {scene['code']}",
                code="intimacy_coordinator_is_participant",
            )
        understudy_id: int | None = None
        if understudy_code is not None:
            understudy = active_person(conn, understudy_code, "understudy")
            if understudy["id"] == person["id"]:
                raise ValidationError(
                    "an understudy cannot understudy themselves",
                    code="intimacy_understudy_is_participant",
                )
            if scene["coordinator_person_id"] == understudy["id"]:
                raise StateError(
                    f"coordinator {understudy['code']} cannot understudy {scene['code']}",
                    code="intimacy_understudy_is_coordinator",
                )
            understudy_id = int(understudy["id"])
        duplicate = conn.execute(
            "SELECT id FROM intimacy_participants WHERE scene_id = ? AND person_id = ?",
            (scene["id"], person["id"]),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{person['code']} already participates in {scene['code']}",
                code="intimacy_participant_exists",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_participants (scene_id, person_id, role_name,"
            " consent_valid_days, boundaries, understudy_person_id, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                scene["id"],
                person["id"],
                clean_text(role_name, "role_name", max_length=120, allow_empty=True),
                consent_valid_days,
                clean_text(boundaries, "boundaries", max_length=1000, allow_empty=True),
                understudy_id,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.participant_add",
            "intimacy_participant",
            int(cursor.lastrowid or 0),
            {"scene": scene["code"], "person": person["code"]},
        )
    return _participant(conn, scene, person_code)


def list_participants(
    conn: sqlite3.Connection, scene_code: str, *, as_of: str | None = None
) -> list[dict[str, Any]]:
    """Participants of one scene with effective consent states."""
    scene = _scene_record(conn, scene_code)
    day = parse_date(as_of, "as_of") if as_of else None
    return _participants(conn, int(scene["id"]), day)


def record_consent(
    conn: sqlite3.Connection,
    actor: str,
    scene_code: str,
    person_code: str,
    *,
    on: str,
    valid_days: int | None = None,
) -> dict[str, Any]:
    """Record consent from pending/declined/withdrawn, or renew expired."""
    actor = require_actor(actor)
    given = parse_date(on, "consent_on")
    if valid_days is not None:
        bounded_int(valid_days, "consent_valid_days", minimum=1, maximum=730)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        if scene["status"] == "retired":
            raise StateError(
                f"scene {scene['code']} is retired; consent cannot be recorded",
                code="intimacy_scene_retired",
            )
        participant = _participant(conn, scene, person_code)
        effective = _effective_consent(participant, given)
        if effective == "consented":
            raise StateError(
                f"{participant['person_code']} already consents to {scene['code']}",
                code="no_change",
            )
        if valid_days is None:
            conn.execute(
                "UPDATE intimacy_participants SET consent_status = 'consented',"
                " consent_on = ? WHERE id = ?",
                (given.isoformat(), participant["id"]),
            )
        else:
            conn.execute(
                "UPDATE intimacy_participants SET consent_status = 'consented',"
                " consent_on = ?, consent_valid_days = ? WHERE id = ?",
                (given.isoformat(), valid_days, participant["id"]),
            )
        audit.record(
            conn,
            actor,
            "intimacy.consent_record",
            "intimacy_participant",
            int(participant["id"]),
            {"scene": scene["code"], "person": participant["person_code"], "on": on},
        )
    return _participant(conn, scene, person_code)


def decline_consent(
    conn: sqlite3.Connection, actor: str, scene_code: str, person_code: str
) -> dict[str, Any]:
    """Decline consent while it is still pending."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        participant = _participant(conn, scene, person_code)
        if participant["consent_status"] != "pending":
            raise StateError(
                f"{participant['person_code']} consent is {participant['consent_status']};"
                " only pending consent can be declined",
                code="bad_consent_transition",
            )
        conn.execute(
            "UPDATE intimacy_participants SET consent_status = 'declined' WHERE id = ?",
            (participant["id"],),
        )
        audit.record(
            conn,
            actor,
            "intimacy.consent_decline",
            "intimacy_participant",
            int(participant["id"]),
            {"scene": scene["code"], "person": participant["person_code"]},
        )
    return _participant(conn, scene, person_code)


def _withdraw_consent_row(
    conn: sqlite3.Connection, actor: str, scene: dict[str, Any], participant: dict[str, Any]
) -> None:
    """Withdraw one consent and cascade; call inside mutate()."""
    conn.execute(
        "UPDATE intimacy_participants SET consent_status = 'withdrawn' WHERE id = ?",
        (participant["id"],),
    )
    audit.record(
        conn,
        actor,
        "intimacy.consent_withdraw",
        "intimacy_participant",
        int(participant["id"]),
        {"scene": scene["code"], "person": participant["person_code"]},
    )
    _drop_approval(conn, actor, scene, f"consent withdrawn by {participant['person_code']}")


def withdraw_consent(
    conn: sqlite3.Connection, actor: str, scene_code: str, person_code: str
) -> dict[str, Any]:
    """Withdraw given consent; approval cannot stand without it."""
    actor = require_actor(actor)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        participant = _participant(conn, scene, person_code)
        if participant["consent_status"] != "consented":
            raise StateError(
                f"{participant['person_code']} consent is {participant['consent_status']};"
                " only given consent can be withdrawn",
                code="bad_consent_transition",
            )
        _withdraw_consent_row(conn, actor, scene, participant)
    return _participant(conn, scene, person_code)


# --------------------------------------------------------------- boundaries


def declare_boundary(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    production_code: str,
    category: str,
    level: str,
    declared_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Declare one boundary; the latest declaration governs."""
    actor = require_actor(actor)
    boundary_code = clean_code(code, "boundary code")
    choice(category, BOUNDARY_CATEGORIES, "category")
    choice(level, BOUNDARY_LEVELS, "level")
    declared = parse_date(declared_on, "declared_on")
    with mutate(conn):
        person = active_person(conn, person_code, "person")
        production = _live_production(conn, production_code)
        if conn.execute(
            "SELECT id FROM intimacy_boundaries WHERE code = ?", (boundary_code,)
        ).fetchone():
            raise ConflictError(
                f"boundary {boundary_code} already exists", code="intimacy_boundary_exists"
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_boundaries (code, person_id, production_id,"
            " category, level, declared_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                boundary_code,
                person["id"],
                production["id"],
                category,
                level,
                declared.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.boundary_declare",
            "intimacy_boundary",
            int(cursor.lastrowid or 0),
            {
                "code": boundary_code,
                "person": person["code"],
                "production": production["code"],
                "category": category,
                "level": level,
            },
        )
    return dict(_boundary_record(conn, boundary_code))


def list_boundaries(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    production_code: str | None = None,
    category: str | None = None,
    current_only: bool = False,
) -> list[dict[str, Any]]:
    """Boundary declarations, optionally only the governing ones."""
    if category is not None:
        choice(category, BOUNDARY_CATEGORIES, "category")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("b.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if production_code is not None:
        clauses.append("b.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if category is not None:
        clauses.append("b.category = ?")
        params.append(category)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT b.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS production_code FROM intimacy_boundaries b"
        " JOIN people p ON p.id = b.person_id"
        " JOIN productions pr ON pr.id = b.production_id"
        f" {where} ORDER BY pr.code, p.name, b.category, b.declared_on, b.id",
        params,
    ).fetchall()
    result = [dict(row) for row in rows]
    if current_only:
        governing: dict[tuple[int, int, str], dict[str, Any]] = {}
        for row in result:
            key = (int(row["person_id"]), int(row["production_id"]), str(row["category"]))
            governing[key] = row
        result = [governing[key] for key in sorted(governing)]
    for row in result:
        current = _current_boundary(
            conn, int(row["person_id"]), int(row["production_id"]), str(row["category"])
        )
        row["governing"] = bool(current is not None and current["id"] == row["id"])
    return result


def current_boundary(
    conn: sqlite3.Connection, person_code: str, production_code: str, category: str
) -> dict[str, Any] | None:
    """The governing boundary for one person/production/category."""
    choice(category, BOUNDARY_CATEGORIES, "category")
    person = people.get_person(conn, person_code)
    production = productions.get_production(conn, production_code)
    return _current_boundary(conn, int(person["id"]), int(production["id"]), category)


# -------------------------------------------------------------------- steps


def add_step(
    conn: sqlite3.Connection,
    actor: str,
    scene_code: str,
    *,
    sequence: int,
    description: str,
    contact_category: str,
    duration_seconds: int,
    consent_checkpoint: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Add one choreography step, refused across a hard boundary."""
    actor = require_actor(actor)
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    bounded_int(duration_seconds, "duration_seconds", minimum=1, maximum=3600)
    choice(contact_category, BOUNDARY_CATEGORIES, "contact_category")
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        _ensure_scene_editable(scene, "step edits")
        for participant in _participants(conn, int(scene["id"])):
            boundary = _current_boundary(
                conn,
                int(participant["person_id"]),
                int(scene["production_id"]),
                contact_category,
            )
            if boundary is not None and boundary["level"] == "not_allowed":
                raise StateError(
                    f"step crosses {participant['person_code']}'s not_allowed"
                    f" boundary on {contact_category} for {scene['production_code']}",
                    code="intimacy_boundary_not_allowed",
                )
        duplicate = conn.execute(
            "SELECT id FROM intimacy_steps WHERE scene_id = ? AND sequence = ?",
            (scene["id"], sequence),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"scene {scene['code']} already has a step {sequence}",
                code="intimacy_step_exists",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_steps (scene_id, sequence, description,"
            " contact_category, duration_seconds, consent_checkpoint, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                scene["id"],
                sequence,
                clean_text(description, "description", max_length=500),
                contact_category,
                duration_seconds,
                int(consent_checkpoint),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.step_add",
            "intimacy_step",
            int(cursor.lastrowid or 0),
            {"scene": scene["code"], "sequence": sequence, "category": contact_category},
        )
    for step in _steps(conn, int(scene["id"])):
        if step["sequence"] == sequence:
            return step
    raise StateError("step vanished after insert", code="invariant_violated")


def list_steps(conn: sqlite3.Connection, scene_code: str) -> list[dict[str, Any]]:
    """Choreography steps of one scene in sequence order."""
    scene = _scene_record(conn, scene_code)
    return _steps(conn, int(scene["id"]))


# --------------------------------------------------------------- rehearsals


def _rehearsal_view(conn: sqlite3.Connection, rehearsal: dict[str, Any]) -> dict[str, Any]:
    view = dict(rehearsal)
    view["closed"] = bool(view["closed"])
    rows = conn.execute(
        "SELECT a.*, p.code AS person_code, p.name AS person_name"
        " FROM intimacy_rehearsal_attendees a JOIN people p ON p.id = a.person_id"
        " WHERE a.rehearsal_id = ? ORDER BY p.name, p.code",
        (view["id"],),
    ).fetchall()
    attendees = []
    for row in rows:
        attendee = dict(row)
        attendee["essential"] = bool(attendee["essential"])
        attendees.append(attendee)
    view["attendees"] = attendees
    view["attendee_count"] = len(attendees)
    return view


def get_rehearsal(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One rehearsal with its attendee list."""
    return _rehearsal_view(conn, _rehearsal_record(conn, code))


def add_rehearsal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    scene_code: str,
    starts_at: str,
    ends_at: str,
    room: str,
    closed: bool | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Book a rehearsal for an assessed-or-later scene.

    Room and coordinator are refused double-booking against live
    (scheduled) rehearsals; back-to-back bookings are fine.
    """
    actor = require_actor(actor)
    rehearsal_code = clean_code(code, "rehearsal code")
    start = parse_datetime(starts_at, "starts_at")
    end = parse_datetime(ends_at, "ends_at")
    if end <= start:
        raise ValidationError("ends_at must be after starts_at", code="bad_datetime_range")
    room_name = clean_text(room, "room", max_length=120)
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        if scene["status"] not in ("assessed", "choreographed", "approved"):
            raise StateError(
                f"scene {scene['code']} is {scene['status']}; rehearsals need an"
                " assessed, choreographed or approved scene",
                code="intimacy_scene_not_assessed",
            )
        is_closed = bool(scene["closed_rehearsal"]) if closed is None else closed
        if conn.execute(
            "SELECT id FROM intimacy_rehearsals WHERE code = ?", (rehearsal_code,)
        ).fetchone():
            raise ConflictError(
                f"rehearsal {rehearsal_code} already exists",
                code="intimacy_rehearsal_exists",
            )
        room_clash = conn.execute(
            "SELECT code FROM intimacy_rehearsals WHERE status = 'scheduled'"
            " AND lower(room) = lower(?) AND starts_at < ? AND ? < ends_at"
            " ORDER BY starts_at LIMIT 1",
            (room_name, format_datetime(end), format_datetime(start)),
        ).fetchone()
        if room_clash is not None:
            raise ConflictError(
                f"room {room_name} is already booked by rehearsal {room_clash['code']}",
                code="intimacy_room_double_booked",
            )
        if scene["coordinator_person_id"] is not None:
            coord_clash = conn.execute(
                "SELECT r.code FROM intimacy_rehearsals r"
                " JOIN intimacy_scenes s ON s.id = r.scene_id"
                " WHERE r.status = 'scheduled' AND s.coordinator_person_id = ?"
                " AND r.starts_at < ? AND ? < r.ends_at ORDER BY r.starts_at LIMIT 1",
                (
                    scene["coordinator_person_id"],
                    format_datetime(end),
                    format_datetime(start),
                ),
            ).fetchone()
            if coord_clash is not None:
                raise ConflictError(
                    f"coordinator {scene['coordinator_code']} is already booked"
                    f" by rehearsal {coord_clash['code']}",
                    code="intimacy_coordinator_double_booked",
                )
        cursor = conn.execute(
            "INSERT INTO intimacy_rehearsals (code, scene_id, starts_at, ends_at,"
            " room, closed, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                rehearsal_code,
                scene["id"],
                format_datetime(start),
                format_datetime(end),
                room_name,
                int(is_closed),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rehearsal_add",
            "intimacy_rehearsal",
            int(cursor.lastrowid or 0),
            {"code": rehearsal_code, "scene": scene["code"], "room": room_name},
        )
    return get_rehearsal(conn, rehearsal_code)


def list_rehearsals(
    conn: sqlite3.Connection,
    *,
    scene_code: str | None = None,
    status: str | None = None,
    room: str | None = None,
) -> list[dict[str, Any]]:
    """Rehearsals in start order, optionally filtered."""
    if status is not None:
        choice(status, REHEARSAL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if scene_code is not None:
        clauses.append("r.scene_id = ?")
        params.append(_scene_record(conn, scene_code)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    if room is not None:
        clauses.append("lower(r.room) = lower(?)")
        params.append(clean_text(room, "room", max_length=120))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.code FROM intimacy_rehearsals r {where} ORDER BY r.starts_at, r.code",
        params,
    ).fetchall()
    return [get_rehearsal(conn, str(row["code"])) for row in rows]


def add_rehearsal_attendee(
    conn: sqlite3.Connection,
    actor: str,
    rehearsal_code: str,
    person_code: str,
    *,
    essential: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Add one attendee, honouring the closed-rehearsal rule.

    In a closed rehearsal only participants, understudies, the
    coordinator and people explicitly marked essential may attend.
    """
    actor = require_actor(actor)
    with mutate(conn):
        rehearsal = _rehearsal_record(conn, rehearsal_code)
        if rehearsal["status"] != "scheduled":
            raise StateError(
                f"rehearsal {rehearsal['code']} is {rehearsal['status']};"
                " attendees cannot be added",
                code="bad_intimacy_transition",
            )
        person = active_person(conn, person_code, "attendee")
        scene = _scene_record(conn, str(rehearsal["scene_code"]))
        if rehearsal["closed"] and not essential:
            allowed = {int(scene["coordinator_person_id"] or 0)}
            for participant in _participants(conn, int(scene["id"])):
                allowed.add(int(participant["person_id"]))
                if participant["understudy_person_id"] is not None:
                    allowed.add(int(participant["understudy_person_id"]))
            if int(person["id"]) not in allowed:
                raise StateError(
                    f"{person['code']} is not a participant, understudy, coordinator"
                    f" or essential attendee of closed rehearsal {rehearsal['code']}",
                    code="intimacy_closed_rehearsal_attendee",
                )
        duplicate = conn.execute(
            "SELECT id FROM intimacy_rehearsal_attendees"
            " WHERE rehearsal_id = ? AND person_id = ?",
            (rehearsal["id"], person["id"]),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{person['code']} already attends rehearsal {rehearsal['code']}",
                code="intimacy_attendee_exists",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_rehearsal_attendees (rehearsal_id, person_id,"
            " essential, notes) VALUES (?, ?, ?, ?)",
            (
                rehearsal["id"],
                person["id"],
                int(essential),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rehearsal_attendee_add",
            "intimacy_rehearsal_attendee",
            int(cursor.lastrowid or 0),
            {
                "rehearsal": rehearsal["code"],
                "person": person["code"],
                "essential": essential,
            },
        )
    return get_rehearsal(conn, rehearsal_code)


def complete_rehearsal(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Complete a scheduled rehearsal."""
    actor = require_actor(actor)
    with mutate(conn):
        rehearsal = _rehearsal_record(conn, code)
        if rehearsal["status"] != "scheduled":
            raise StateError(
                f"rehearsal {rehearsal['code']} is {rehearsal['status']} and cannot complete",
                code="bad_intimacy_transition",
            )
        conn.execute(
            "UPDATE intimacy_rehearsals SET status = 'completed' WHERE id = ?",
            (rehearsal["id"],),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rehearsal_complete",
            "intimacy_rehearsal",
            int(rehearsal["id"]),
            {"code": rehearsal["code"]},
        )
    return get_rehearsal(conn, code)


def cancel_rehearsal(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled rehearsal, with a reason."""
    actor = require_actor(actor)
    with mutate(conn):
        rehearsal = _rehearsal_record(conn, code)
        if rehearsal["status"] != "scheduled":
            raise StateError(
                f"rehearsal {rehearsal['code']} is {rehearsal['status']} and cannot cancel",
                code="bad_intimacy_transition",
            )
        conn.execute(
            "UPDATE intimacy_rehearsals SET status = 'cancelled', cancel_reason = ?"
            " WHERE id = ?",
            (clean_text(reason, "reason", max_length=500), rehearsal["id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rehearsal_cancel",
            "intimacy_rehearsal",
            int(rehearsal["id"]),
            {"code": rehearsal["code"]},
        )
    return get_rehearsal(conn, code)


# ------------------------------------------------------------------- riders


def add_rider(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    person_code: str,
    version: int,
    terms: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft one version of a person's intimacy rider."""
    actor = require_actor(actor)
    rider_code = clean_code(code, "rider code")
    bounded_int(version, "version", minimum=1, maximum=10_000)
    with mutate(conn):
        production = _live_production(conn, production_code)
        person = active_person(conn, person_code, "rider person")
        if conn.execute("SELECT id FROM intimacy_riders WHERE code = ?", (rider_code,)).fetchone():
            raise ConflictError(f"rider {rider_code} already exists", code="intimacy_rider_exists")
        duplicate = conn.execute(
            "SELECT code FROM intimacy_riders WHERE production_id = ?"
            " AND person_id = ? AND version = ?",
            (production["id"], person["id"], version),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{person['code']} already has rider version {version}"
                f" for {production['code']} ({duplicate['code']})",
                code="intimacy_rider_version_exists",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_riders (code, production_id, person_id, version,"
            " terms, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                rider_code,
                production["id"],
                person["id"],
                version,
                clean_text(terms, "terms", max_length=4000),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rider_add",
            "intimacy_rider",
            int(cursor.lastrowid or 0),
            {
                "code": rider_code,
                "production": production["code"],
                "person": person["code"],
                "version": version,
            },
        )
    return dict(_rider_record(conn, rider_code))


def get_rider(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One rider with production/person codes resolved."""
    return dict(_rider_record(conn, code))


def list_riders(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    person_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Riders by production, person and version, optionally filtered."""
    if status is not None:
        choice(status, RIDER_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("r.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if person_code is not None:
        clauses.append("r.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT r.*, pr.code AS production_code, p.code AS person_code,"
        " p.name AS person_name FROM intimacy_riders r"
        " JOIN productions pr ON pr.id = r.production_id"
        " JOIN people p ON p.id = r.person_id"
        f" {where} ORDER BY pr.code, p.name, r.version",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def sign_rider(
    conn: sqlite3.Connection, actor: str, code: str, *, signed_on: str
) -> dict[str, Any]:
    """Sign a draft rider, superseding any previously signed one."""
    actor = require_actor(actor)
    signed = parse_date(signed_on, "signed_on")
    with mutate(conn):
        rider = _rider_record(conn, code)
        if rider["status"] != "draft":
            raise StateError(
                f"rider {rider['code']} is {rider['status']} and cannot be signed",
                code="bad_intimacy_transition",
            )
        superseded = conn.execute(
            "SELECT id, code FROM intimacy_riders WHERE production_id = ?"
            " AND person_id = ? AND status = 'signed'",
            (rider["production_id"], rider["person_id"]),
        ).fetchall()
        for old in superseded:
            conn.execute(
                "UPDATE intimacy_riders SET status = 'superseded' WHERE id = ?",
                (old["id"],),
            )
            audit.record(
                conn,
                actor,
                "intimacy.rider_supersede",
                "intimacy_rider",
                int(old["id"]),
                {"code": old["code"], "by": rider["code"]},
            )
        conn.execute(
            "UPDATE intimacy_riders SET status = 'signed', signed_on = ? WHERE id = ?",
            (signed.isoformat(), rider["id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.rider_sign",
            "intimacy_rider",
            int(rider["id"]),
            {"code": rider["code"], "signed_on": signed.isoformat()},
        )
    return dict(_rider_record(conn, code))


# ----------------------------------------------------------------- garments


def _garment_counts(conn: sqlite3.Connection, garment_id: int) -> dict[str, int]:
    rows = conn.execute(
        "SELECT laundry_status, COALESCE(SUM(quantity), 0) AS n"
        " FROM intimacy_garment_loans WHERE garment_id = ? GROUP BY laundry_status",
        (garment_id,),
    ).fetchall()
    counts = {status: 0 for status in LAUNDRY_STATUSES}
    for row in rows:
        counts[str(row["laundry_status"])] = int(row["n"])
    return counts


def get_garment(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One garment line with stock arithmetic in exact cents."""
    garment = _garment_record(conn, code)
    counts = _garment_counts(conn, int(garment["id"]))
    unit = int(garment["unit_cost_cents"])
    garment["out_quantity"] = counts["out"]
    garment["in_laundry_quantity"] = counts["in_laundry"]
    garment["clean_quantity"] = counts["clean"]
    garment["lost_quantity"] = counts["lost"]
    garment["available_quantity"] = int(garment["quantity"]) - counts["out"] - counts["in_laundry"]
    garment["stock_value_cents"] = int(garment["quantity"]) * unit
    garment["available_value_cents"] = garment["available_quantity"] * unit
    garment["out_value_cents"] = counts["out"] * unit
    garment["in_laundry_value_cents"] = counts["in_laundry"] * unit
    garment["lost_value_cents"] = counts["lost"] * unit
    return garment


def add_garment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    quantity: int,
    size: str = "",
    unit_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one garment/barrier stock line."""
    actor = require_actor(actor)
    garment_code = clean_code(code, "garment code")
    choice(kind, GARMENT_KINDS, "kind")
    bounded_int(quantity, "quantity", minimum=0, maximum=1_000_000)
    bounded_cents(unit_cost_cents, "unit_cost_cents")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM intimacy_garments WHERE code = ?", (garment_code,)
        ).fetchone():
            raise ConflictError(
                f"garment {garment_code} already exists", code="intimacy_garment_exists"
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_garments (code, name, kind, size, quantity,"
            " unit_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                garment_code,
                clean_text(name, "name", max_length=200),
                kind,
                clean_text(size, "size", max_length=40, allow_empty=True),
                quantity,
                unit_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_add",
            "intimacy_garment",
            int(cursor.lastrowid or 0),
            {"code": garment_code, "kind": kind, "quantity": quantity},
        )
    return get_garment(conn, garment_code)


def list_garments(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Garment stock lines by kind and name, optionally filtered."""
    if kind is not None:
        choice(kind, GARMENT_KINDS, "kind")
    if status is not None:
        choice(status, GARMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM intimacy_garments {where} ORDER BY kind, name, code", params
    ).fetchall()
    return [get_garment(conn, str(row["code"])) for row in rows]


def retire_garment(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a garment line; refused while stock is out or in laundry."""
    actor = require_actor(actor)
    with mutate(conn):
        garment = get_garment(conn, code)
        if garment["status"] == "retired":
            raise StateError(f"garment {garment['code']} is already retired", code="no_change")
        if garment["out_quantity"] or garment["in_laundry_quantity"]:
            raise StateError(
                f"garment {garment['code']} still has stock out or in laundry",
                code="intimacy_garment_in_use",
            )
        conn.execute(
            "UPDATE intimacy_garments SET status = 'retired' WHERE id = ?", (garment["id"],)
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_retire",
            "intimacy_garment",
            int(garment["id"]),
            {"code": garment["code"]},
        )
    return get_garment(conn, code)


def _loan_view(loan: dict[str, Any]) -> dict[str, Any]:
    view = dict(loan)
    view["value_cents"] = int(view["quantity"]) * int(view["unit_cost_cents"])
    return view


def get_garment_loan(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One garment loan with its value in cents."""
    return _loan_view(_loan_record(conn, code))


def list_garment_loans(
    conn: sqlite3.Connection,
    *,
    garment_code: str | None = None,
    person_code: str | None = None,
    scene_code: str | None = None,
    laundry_status: str | None = None,
) -> list[dict[str, Any]]:
    """Garment loans in loan order, optionally filtered."""
    if laundry_status is not None:
        choice(laundry_status, LAUNDRY_STATUSES, "laundry_status")
    clauses: list[str] = []
    params: list[Any] = []
    if garment_code is not None:
        clauses.append("l.garment_id = ?")
        params.append(_garment_record(conn, garment_code)["id"])
    if person_code is not None:
        clauses.append("l.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if scene_code is not None:
        clauses.append("l.scene_id = ?")
        params.append(_scene_record(conn, scene_code)["id"])
    if laundry_status is not None:
        clauses.append("l.laundry_status = ?")
        params.append(laundry_status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT l.code FROM intimacy_garment_loans l" f" {where} ORDER BY l.loaned_at, l.code",
        params,
    ).fetchall()
    return [get_garment_loan(conn, str(row["code"])) for row in rows]


def loan_garment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    garment_code: str,
    person_code: str,
    quantity: int,
    loaned_at: str,
    scene_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Loan garments from available stock.

    With a scene named, the borrower must be a participant of that
    scene whose consent is current on the loan date.
    """
    actor = require_actor(actor)
    loan_code = clean_code(code, "loan code")
    bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
    loaned = parse_datetime(loaned_at, "loaned_at")
    with mutate(conn):
        garment = get_garment(conn, garment_code)
        if garment["status"] != "active":
            raise StateError(
                f"garment {garment['code']} is {garment['status']}",
                code="intimacy_garment_retired",
            )
        person = active_person(conn, person_code, "borrower")
        scene_id: int | None = None
        if scene_code is not None:
            scene = _scene_record(conn, scene_code)
            if scene["status"] == "retired":
                raise StateError(f"scene {scene['code']} is retired", code="intimacy_scene_retired")
            participant = _participant(conn, scene, person_code)
            effective = _effective_consent(participant, loaned.date())
            if effective != "consented":
                raise StateError(
                    f"{person['code']} consent for {scene['code']} is {effective};"
                    " scene garments loan only to consented participants",
                    code="intimacy_loan_not_consented",
                )
            scene_id = int(scene["id"])
        if conn.execute(
            "SELECT id FROM intimacy_garment_loans WHERE code = ?", (loan_code,)
        ).fetchone():
            raise ConflictError(f"loan {loan_code} already exists", code="intimacy_loan_exists")
        fresh = get_garment(conn, garment_code)
        if quantity > int(fresh["available_quantity"]):
            raise StateError(
                f"garment {garment['code']} has {fresh['available_quantity']}"
                f" available; cannot loan {quantity}",
                code="intimacy_garment_unavailable",
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_garment_loans (code, garment_id, person_id,"
            " scene_id, quantity, loaned_at, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                loan_code,
                garment["id"],
                person["id"],
                scene_id,
                quantity,
                format_datetime(loaned),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_loan",
            "intimacy_garment_loan",
            int(cursor.lastrowid or 0),
            {
                "code": loan_code,
                "garment": garment["code"],
                "person": person["code"],
                "quantity": quantity,
            },
        )
    return get_garment_loan(conn, loan_code)


def return_garment(
    conn: sqlite3.Connection, actor: str, loan_code: str, *, returned_at: str
) -> dict[str, Any]:
    """Return an out loan into the laundry."""
    actor = require_actor(actor)
    returned = parse_datetime(returned_at, "returned_at")
    with mutate(conn):
        loan = _loan_record(conn, loan_code)
        if loan["laundry_status"] != "out":
            raise StateError(
                f"loan {loan['code']} is {loan['laundry_status']} and cannot be returned",
                code="bad_intimacy_transition",
            )
        if format_datetime(returned) < str(loan["loaned_at"]):
            raise ValidationError("returned_at is before loaned_at", code="bad_datetime_range")
        conn.execute(
            "UPDATE intimacy_garment_loans SET laundry_status = 'in_laundry',"
            " returned_at = ? WHERE id = ?",
            (format_datetime(returned), loan["id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_return",
            "intimacy_garment_loan",
            int(loan["id"]),
            {"code": loan["code"], "garment": loan["garment_code"]},
        )
    return get_garment_loan(conn, loan_code)


def laundry_done(conn: sqlite3.Connection, actor: str, loan_code: str) -> dict[str, Any]:
    """Mark an in-laundry loan clean; the stock is available again."""
    actor = require_actor(actor)
    with mutate(conn):
        loan = _loan_record(conn, loan_code)
        if loan["laundry_status"] != "in_laundry":
            raise StateError(
                f"loan {loan['code']} is {loan['laundry_status']}; only in-laundry"
                " garments can finish laundry",
                code="bad_intimacy_transition",
            )
        conn.execute(
            "UPDATE intimacy_garment_loans SET laundry_status = 'clean' WHERE id = ?",
            (loan["id"],),
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_laundry_done",
            "intimacy_garment_loan",
            int(loan["id"]),
            {"code": loan["code"], "garment": loan["garment_code"]},
        )
    return get_garment_loan(conn, loan_code)


def mark_garment_lost(conn: sqlite3.Connection, actor: str, loan_code: str) -> dict[str, Any]:
    """Mark an out/in-laundry loan lost, permanently reducing stock."""
    actor = require_actor(actor)
    with mutate(conn):
        loan = _loan_record(conn, loan_code)
        if loan["laundry_status"] not in ("out", "in_laundry"):
            raise StateError(
                f"loan {loan['code']} is {loan['laundry_status']} and cannot be marked lost",
                code="bad_intimacy_transition",
            )
        conn.execute(
            "UPDATE intimacy_garment_loans SET laundry_status = 'lost' WHERE id = ?",
            (loan["id"],),
        )
        conn.execute(
            "UPDATE intimacy_garments SET quantity = quantity - ? WHERE id = ?",
            (loan["quantity"], loan["garment_id"]),
        )
        audit.record(
            conn,
            actor,
            "intimacy.garment_lost",
            "intimacy_garment_loan",
            int(loan["id"]),
            {
                "code": loan["code"],
                "garment": loan["garment_code"],
                "quantity": loan["quantity"],
            },
        )
    return get_garment_loan(conn, loan_code)


# ----------------------------------------------------------------- check-ins


def add_checkin(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    scene_code: str,
    person_code: str,
    kind: str,
    status: str,
    checked_at: str,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one participant check-in.

    A ``withdrawn`` check-in withdraws that participant's consent,
    dropping an approved scene back to choreographed.
    """
    actor = require_actor(actor)
    checkin_code = clean_code(code, "check-in code")
    choice(kind, CHECKIN_KINDS, "kind")
    choice(status, CHECKIN_STATUSES, "status")
    checked = parse_datetime(checked_at, "checked_at")
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        if scene["status"] == "retired":
            raise StateError(
                f"scene {scene['code']} is retired; check-ins are closed",
                code="intimacy_scene_retired",
            )
        participant = _participant(conn, scene, person_code)
        if performance_id is not None:
            row = conn.execute(
                "SELECT id, production_id FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if row is None:
                raise NotFoundError(
                    f"performance #{performance_id} not found", code="performance_not_found"
                )
            if int(row["production_id"]) != int(scene["production_id"]):
                raise StateError(
                    f"performance #{performance_id} is not part of" f" {scene['production_code']}",
                    code="intimacy_performance_mismatch",
                )
        if conn.execute(
            "SELECT id FROM intimacy_checkins WHERE code = ?", (checkin_code,)
        ).fetchone():
            raise ConflictError(
                f"check-in {checkin_code} already exists", code="intimacy_checkin_exists"
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_checkins (code, scene_id, person_id,"
            " performance_id, kind, status, checked_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                checkin_code,
                scene["id"],
                participant["person_id"],
                performance_id,
                kind,
                status,
                format_datetime(checked),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.checkin_add",
            "intimacy_checkin",
            int(cursor.lastrowid or 0),
            {
                "code": checkin_code,
                "scene": scene["code"],
                "person": participant["person_code"],
                "kind": kind,
                "status": status,
            },
        )
        if status == "withdrawn" and participant["consent_status"] != "withdrawn":
            _withdraw_consent_row(conn, actor, scene, participant)
    return dict(_checkin_record(conn, checkin_code))


def list_checkins(
    conn: sqlite3.Connection,
    *,
    scene_code: str | None = None,
    person_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Check-ins in checked order, optionally filtered."""
    if kind is not None:
        choice(kind, CHECKIN_KINDS, "kind")
    if status is not None:
        choice(status, CHECKIN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if scene_code is not None:
        clauses.append("k.scene_id = ?")
        params.append(_scene_record(conn, scene_code)["id"])
    if person_code is not None:
        clauses.append("k.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if kind is not None:
        clauses.append("k.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("k.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT k.*, s.code AS scene_code, p.code AS person_code,"
        " p.name AS person_name FROM intimacy_checkins k"
        " JOIN intimacy_scenes s ON s.id = k.scene_id"
        " JOIN people p ON p.id = k.person_id"
        f" {where} ORDER BY k.checked_at, k.id",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


# ----------------------------------------------------------------- incidents


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    scene_code: str,
    reported_by: str,
    severity: str,
    description: str,
    reported_by_person_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Report one incident; critical drops an approved scene."""
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, SEVERITIES, "severity")
    with mutate(conn):
        scene = _scene_record(conn, scene_code)
        reporter_id: int | None = None
        if reported_by_person_code is not None:
            reporter_id = int(people.get_person(conn, reported_by_person_code)["id"])
        if conn.execute(
            "SELECT id FROM intimacy_incidents WHERE code = ?", (incident_code,)
        ).fetchone():
            raise ConflictError(
                f"incident {incident_code} already exists", code="intimacy_incident_exists"
            )
        cursor = conn.execute(
            "INSERT INTO intimacy_incidents (code, scene_id,"
            " reported_by_person_id, reported_by, severity, description, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                incident_code,
                scene["id"],
                reporter_id,
                clean_text(reported_by, "reported_by", max_length=200),
                severity,
                clean_text(description, "description", max_length=2000),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.incident_add",
            "intimacy_incident",
            int(cursor.lastrowid or 0),
            {"code": incident_code, "scene": scene["code"], "severity": severity},
        )
        if severity == "critical":
            _drop_approval(conn, actor, scene, f"critical incident {incident_code}")
    return dict(_incident_record(conn, incident_code))


def get_incident(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One incident with scene codes resolved."""
    return dict(_incident_record(conn, code))


def list_incidents(
    conn: sqlite3.Connection,
    *,
    scene_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """Incidents in report order, optionally filtered."""
    if status is not None:
        choice(status, INCIDENT_STATUSES, "status")
    if severity is not None:
        choice(severity, SEVERITIES, "severity")
    clauses: list[str] = []
    params: list[Any] = []
    if scene_code is not None:
        clauses.append("i.scene_id = ?")
        params.append(_scene_record(conn, scene_code)["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("i.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.*, s.code AS scene_code, s.title AS scene_title,"
        " s.status AS scene_status, p.code AS reported_by_person_code"
        " FROM intimacy_incidents i JOIN intimacy_scenes s ON s.id = i.scene_id"
        " LEFT JOIN people p ON p.id = i.reported_by_person_id"
        f" {where} ORDER BY i.id",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def review_incident(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open incident under review."""
    actor = require_actor(actor)
    with mutate(conn):
        incident = _incident_record(conn, code)
        if incident["status"] != "open":
            raise StateError(
                f"incident {incident['code']} is {incident['status']} and cannot be reviewed",
                code="bad_intimacy_transition",
            )
        conn.execute(
            "UPDATE intimacy_incidents SET status = 'under_review' WHERE id = ?",
            (incident["id"],),
        )
        audit.record(
            conn,
            actor,
            "intimacy.incident_review",
            "intimacy_incident",
            int(incident["id"]),
            {"code": incident["code"]},
        )
    return dict(_incident_record(conn, code))


def resolve_incident(
    conn: sqlite3.Connection, actor: str, code: str, *, resolution: str
) -> dict[str, Any]:
    """Resolve an incident; the reporter cannot resolve their own."""
    actor = require_actor(actor)
    with mutate(conn):
        incident = _incident_record(conn, code)
        if incident["status"] not in OPEN_INCIDENT_STATUSES:
            raise StateError(
                f"incident {incident['code']} is {incident['status']} and cannot resolve",
                code="bad_intimacy_transition",
            )
        if actor.strip().lower() == str(incident["reported_by"]).strip().lower():
            raise StateError(
                f"{actor} reported {incident['code']}; resolution needs someone else",
                code="intimacy_incident_self_resolution",
            )
        conn.execute(
            "UPDATE intimacy_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (
                clean_text(resolution, "resolution", max_length=2000),
                actor,
                incident["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "intimacy.incident_resolve",
            "intimacy_incident",
            int(incident["id"]),
            {"code": incident["code"], "scene": incident["scene_code"]},
        )
    return dict(_incident_record(conn, code))


# ------------------------------------------------------------------ reports


def _latest_checkin_status(conn: sqlite3.Connection, scene_id: int, person_id: int) -> str | None:
    row = conn.execute(
        "SELECT status FROM intimacy_checkins WHERE scene_id = ? AND person_id = ?"
        " ORDER BY checked_at DESC, id DESC LIMIT 1",
        (scene_id, person_id),
    ).fetchone()
    return str(row["status"]) if row is not None else None


def _readiness(conn: sqlite3.Connection, scene: dict[str, Any], as_of: date) -> dict[str, Any]:
    """The approval gate for one scene as of a date."""
    blockers: list[str] = []
    warnings: list[str] = []
    if scene["status"] in ("draft", "assessed"):
        blockers.append(f"scene is {scene['status']}, not choreographed")
    elif scene["status"] == "retired":
        blockers.append("scene is retired")
    if scene["coordinator_person_id"] is None:
        blockers.append("no coordinator assigned")
    participants = _participants(conn, int(scene["id"]), as_of)
    if not participants:
        blockers.append("no participants named")
    consent_states: list[dict[str, Any]] = []
    horizon = as_of + timedelta(days=EXPIRY_WARNING_DAYS)
    for participant in participants:
        effective = str(participant["effective_consent"])
        expires = _consent_expires_on(participant)
        rider = _signed_rider(conn, int(scene["production_id"]), int(participant["person_id"]))
        consent_states.append(
            {
                "person_code": participant["person_code"],
                "person_name": participant["person_name"],
                "role_name": participant["role_name"],
                "consent_status": participant["consent_status"],
                "effective_consent": effective,
                "consent_on": participant["consent_on"],
                "consent_expires_on": expires.isoformat() if expires else None,
                "understudy_code": participant["understudy_code"],
                "signed_rider_code": rider["code"] if rider else None,
            }
        )
        if effective != "consented":
            blockers.append(f"{participant['person_code']} consent is {effective}")
        elif expires is not None and expires <= horizon:
            warnings.append(f"{participant['person_code']} consent expires {expires.isoformat()}")
        if scene["nudity_level"] != "none" and rider is None:
            blockers.append(
                f"{participant['person_code']} has no signed rider"
                f" for {scene['production_code']}"
            )
        if (
            _latest_checkin_status(conn, int(scene["id"]), int(participant["person_id"]))
            == "concern"
        ):
            blockers.append(f"{participant['person_code']} latest check-in is a concern")
    steps = _steps(conn, int(scene["id"]))
    problem = _sequence_problem(steps)
    if problem is not None:
        blockers.append(problem)
    checkpoints = sum(1 for step in steps if step["consent_checkpoint"])
    if (scene["kind"] == "simulated_sex" or scene["nudity_level"] != "none") and not checkpoints:
        blockers.append("no consent-checkpoint step for a simulated-sex/nudity scene")
    for step in steps:
        for participant in participants:
            boundary = _current_boundary(
                conn,
                int(participant["person_id"]),
                int(scene["production_id"]),
                str(step["contact_category"]),
            )
            if boundary is None:
                continue
            if boundary["level"] == "not_allowed":
                blockers.append(
                    f"step {step['sequence']} crosses {participant['person_code']}'s"
                    f" not_allowed boundary on {step['contact_category']}"
                )
            elif boundary["level"] == "ask_first":
                warnings.append(
                    f"step {step['sequence']} is ask_first for"
                    f" {participant['person_code']} on {step['contact_category']}"
                )
    incidents = _open_incidents(conn, int(scene["id"]))
    for incident in incidents:
        blockers.append(
            f"incident {incident['code']} is {incident['status']}" f" ({incident['severity']})"
        )
    completed = conn.execute(
        "SELECT COUNT(*) AS n FROM intimacy_rehearsals"
        " WHERE scene_id = ? AND status = 'completed'",
        (scene["id"],),
    ).fetchone()
    if not int(completed["n"]):
        warnings.append("no completed intimacy rehearsal")
    if not scene["closed_rehearsal"]:
        warnings.append("rehearsals are not closed by default")
    return {
        "scene_code": scene["code"],
        "title": scene["title"],
        "production_code": scene["production_code"],
        "kind": scene["kind"],
        "nudity_level": scene["nudity_level"],
        "status": scene["status"],
        "coordinator_code": scene["coordinator_code"],
        "as_of": as_of.isoformat(),
        "ready": not blockers,
        "blockers": blockers,
        "blocker_count": len(blockers),
        "warnings": warnings,
        "warning_count": len(warnings),
        "participants": consent_states,
        "participant_count": len(participants),
        "steps_count": len(steps),
        "total_seconds": sum(int(step["duration_seconds"]) for step in steps),
        "consent_checkpoints": checkpoints,
        "open_incidents": incidents,
        "open_incident_count": len(incidents),
        "completed_rehearsals": int(completed["n"]),
    }


def readiness(
    conn: sqlite3.Connection, scene_code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """Readiness report for one scene: the exact approval gate."""
    scene = _scene_record(conn, scene_code)
    day = parse_date(as_of, "as_of") if as_of else date.today()
    return _readiness(conn, scene, day)


def consent_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = EXPIRY_WARNING_DAYS
) -> dict[str, Any]:
    """Consents expiring soon, expired, declined or withdrawn.

    Retired scenes are excluded: their consent paperwork is history,
    not a live obligation.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    horizon = day + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT ip.*, p.code AS person_code, p.name AS person_name,"
        " u.code AS understudy_code, u.name AS understudy_name,"
        " s.code AS scene_code, s.production_id, pr.code AS production_code"
        " FROM intimacy_participants ip"
        " JOIN people p ON p.id = ip.person_id"
        " LEFT JOIN people u ON u.id = ip.understudy_person_id"
        " JOIN intimacy_scenes s ON s.id = ip.scene_id"
        " JOIN productions pr ON pr.id = s.production_id"
        " WHERE s.status <> 'retired' ORDER BY pr.code, s.code, p.name",
    ).fetchall()
    expiring: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    declined: list[dict[str, Any]] = []
    withdrawn: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    for row in rows:
        view = _participant_view(dict(row), day)
        effective = str(view["effective_consent"])
        expires = _consent_expires_on(view)
        if effective == "expired":
            expired.append(view)
        elif effective == "consented" and expires is not None and expires <= horizon:
            expiring.append(view)
        elif effective == "declined":
            declined.append(view)
        elif effective == "withdrawn":
            withdrawn.append(view)
        elif effective == "pending":
            pending.append(view)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "expiring": expiring,
        "expired": expired,
        "declined": declined,
        "withdrawn": withdrawn,
        "pending": pending,
        "expiring_count": len(expiring),
        "expired_count": len(expired),
        "declined_count": len(declined),
        "withdrawn_count": len(withdrawn),
        "pending_count": len(pending),
        "has_blockers": bool(expired or declined or withdrawn),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Scene states, readiness, incidents, garments, rehearsals, consent."""
    day = parse_date(as_of, "as_of")
    scenes = list_scenes(conn)
    by_status = {status: 0 for status in SCENE_STATUSES}
    for scene in scenes:
        by_status[str(scene["status"])] += 1
    not_ready: list[dict[str, Any]] = []
    ready_count = 0
    for scene in scenes:
        if scene["status"] == "retired":
            continue
        gate = _readiness(conn, _scene_record(conn, str(scene["code"])), day)
        if gate["ready"]:
            ready_count += 1
        else:
            not_ready.append(
                {
                    "scene_code": scene["code"],
                    "production_code": scene["production_code"],
                    "status": scene["status"],
                    "blocker_count": gate["blocker_count"],
                    "blockers": gate["blockers"],
                }
            )
    incident_rows = conn.execute(
        "SELECT severity, COUNT(*) AS n FROM intimacy_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall()
    by_severity = {severity: 0 for severity in SEVERITIES}
    for row in incident_rows:
        by_severity[str(row["severity"])] = int(row["n"])
    garments = list_garments(conn)
    window_end = day + timedelta(days=EXPIRY_WARNING_DAYS)
    upcoming_rows = conn.execute(
        "SELECT code FROM intimacy_rehearsals WHERE status = 'scheduled'"
        " AND starts_at >= ? AND starts_at < ? ORDER BY starts_at, code",
        (f"{day.isoformat()}T00:00", f"{window_end.isoformat()}T00:00"),
    ).fetchall()
    upcoming = [get_rehearsal(conn, str(row["code"])) for row in upcoming_rows]
    consent = consent_report(conn, as_of=day.isoformat())
    critical_open = by_severity["critical"]
    return {
        "as_of": day.isoformat(),
        "scenes_by_status": by_status,
        "scene_count": len(scenes),
        "ready_count": ready_count,
        "not_ready": not_ready,
        "not_ready_count": len(not_ready),
        "blocker_count": sum(int(item["blocker_count"]) for item in not_ready),
        "open_incidents_by_severity": by_severity,
        "open_incident_count": sum(by_severity.values()),
        "critical_open_count": critical_open,
        "garments_out_quantity": sum(int(g["out_quantity"]) for g in garments),
        "garments_in_laundry_quantity": sum(int(g["in_laundry_quantity"]) for g in garments),
        "garments_lost_quantity": sum(int(g["lost_quantity"]) for g in garments),
        "garment_stock_value_cents": sum(int(g["stock_value_cents"]) for g in garments),
        "garments_out_value_cents": sum(int(g["out_value_cents"]) for g in garments),
        "garments_in_laundry_value_cents": sum(int(g["in_laundry_value_cents"]) for g in garments),
        "garments_lost_value_cents": sum(int(g["lost_value_cents"]) for g in garments),
        "upcoming_rehearsals": upcoming,
        "upcoming_rehearsal_count": len(upcoming),
        "expiring_consent_count": consent["expiring_count"],
        "expired_consent_count": consent["expired_count"],
        "declined_consent_count": consent["declined_count"],
        "withdrawn_consent_count": consent["withdrawn_count"],
        "pending_consent_count": consent["pending_count"],
        "has_blockers": bool(not_ready or critical_open),
    }
