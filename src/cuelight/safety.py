"""Safety and compliance: risk assessments, hazards, actions, inspections.

A **risk assessment** is scoped to a production, a venue, or both, and
walks ``draft -> in_review -> approved`` (or ``rejected`` back to
``draft`` for rework, then ``superseded`` / ``expired`` once approved).
Each **hazard** is scored on the usual 5x5 matrix: likelihood times
severity gives an inherent score and band, and after controls are in
place a residual score that may never exceed the inherent one on
either axis. Approval is the gate that matters, so it refuses an
assessment with no hazards, one carrying an open hazard whose
residual (or, unassessed, inherent) band is extreme, and one whose
high-or-worse open hazards have no controls written down.

**Corrective actions** hang off hazards with a due date, an assignee
and a priority; completion needs a note, and verification must come
from a different actor than the person who completed the work, so
nobody signs off their own fix. **Inspections** record venue/stage
checks (fire alarm, rigging, ...) with the next due date; a failure
must say why. The compliance report answers the safety officer's
questions as of an explicit date: assessments by status, open
hazards by residual band, overdue actions, inspections overdue or
due soon, and venues with no currently-valid passing inspection.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions, records, venues
from cuelight.db import mutate, row_dict
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

HAZARD_CATEGORIES = (
    "fire",
    "rigging",
    "electrical",
    "working_at_height",
    "pyrotechnics",
    "crowd",
    "manual_handling",
    "other",
)
ASSESSMENT_STATUSES = (
    "draft",
    "in_review",
    "approved",
    "rejected",
    "superseded",
    "expired",
)
ASSESSMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "draft": ("in_review",),
    "in_review": ("approved", "rejected", "draft"),
    "approved": ("superseded", "expired"),
    "rejected": ("draft",),
    "superseded": (),
    "expired": (),
}
HAZARD_STATUSES = ("open", "mitigated", "accepted", "closed")
ACTION_PRIORITIES = ("low", "medium", "high", "critical")
ACTION_STATUSES = ("open", "in_progress", "done", "verified", "cancelled")
INSPECTION_KINDS = (
    "fire_alarm",
    "emergency_lighting",
    "rigging",
    "electrical",
    "seating",
    "other",
)
INSPECTION_RESULTS = ("pass", "pass_with_actions", "fail")
BANDS = ("low", "medium", "high", "extreme")


def risk_band(score: int) -> str:
    """Band a 1-25 matrix score: low, medium, high or extreme."""
    bounded_int(score, "score", minimum=1, maximum=25)
    if score <= 4:
        return "low"
    if score <= 9:
        return "medium"
    if score <= 16:
        return "high"
    return "extreme"


def _scores(likelihood: int, severity: int) -> tuple[int, str]:
    bounded_int(likelihood, "likelihood", minimum=1, maximum=5)
    bounded_int(severity, "severity", minimum=1, maximum=5)
    score = likelihood * severity
    return score, risk_band(score)


def _residual_check(
    likelihood: int,
    severity: int,
    residual_likelihood: int | None,
    residual_severity: int | None,
) -> None:
    if (residual_likelihood is None) != (residual_severity is None):
        raise ValidationError(
            "residual likelihood and severity must be given together",
            code="residual_incomplete",
        )
    if residual_likelihood is None or residual_severity is None:
        return
    _scores(residual_likelihood, residual_severity)
    if residual_likelihood > likelihood or residual_severity > severity:
        raise ValidationError(
            "residual risk may not exceed inherent risk on either axis"
            f" (inherent {likelihood}x{severity}, residual"
            f" {residual_likelihood}x{residual_severity})",
            code="residual_exceeds_inherent",
        )


# ------------------------------------------------------------- assessments


def _assessment_view(conn: sqlite3.Connection, assessment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, pr.code AS production_code, v.code AS venue_code,
               (SELECT COUNT(*) FROM hazards h WHERE h.assessment_id = a.id)
                   AS hazard_count,
               (SELECT COUNT(*) FROM hazards h
                 WHERE h.assessment_id = a.id AND h.status = 'open')
                   AS open_hazard_count
          FROM risk_assessments a
          LEFT JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN venues v ON v.id = a.venue_id
         WHERE a.id = ?
        """,
        (assessment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"risk assessment #{assessment_id} not found", code="assessment_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    worst = "low"
    for hazard in list_hazards(conn, assessment_id=assessment_id):
        band = str(hazard["residual_band"])
        if BANDS.index(band) > BANDS.index(worst):
            worst = band
    result["worst_residual_band"] = worst if int(result["hazard_count"]) else None
    return result


def get_assessment(conn: sqlite3.Connection, assessment_id: int) -> dict[str, Any]:
    """Fetch one risk assessment with hazard counts and worst band."""
    return _assessment_view(conn, assessment_id)


def add_assessment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    production_code: str | None = None,
    venue_code: str | None = None,
    assessor_name: str = "",
    review_due_on: str | None = None,
) -> dict[str, Any]:
    """Open a draft assessment scoped to a production and/or a venue."""
    assessment_code = clean_code(code, "assessment code")
    if production_code is None and venue_code is None:
        raise ValidationError(
            "an assessment must be scoped to a production, a venue, or both",
            code="assessment_unscoped",
        )
    with mutate(conn):
        production_id = (
            int(productions.get_production(conn, production_code)["id"])
            if production_code is not None
            else None
        )
        venue_id = int(venues.get_venue(conn, venue_code)["id"]) if venue_code is not None else None
        due = parse_date(review_due_on, "review_due_on").isoformat() if review_due_on else None
        clash = conn.execute(
            "SELECT id FROM risk_assessments WHERE code = ?", (assessment_code,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"risk assessment {assessment_code} already exists (#{clash['id']})",
                code="assessment_exists",
            )
        cursor = conn.execute(
            "INSERT INTO risk_assessments (code, title, production_id, venue_id,"
            " assessor_name, review_due_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                assessment_code,
                clean_text(title, "title"),
                production_id,
                venue_id,
                clean_text(assessor_name, "assessor_name", allow_empty=True),
                due,
            ),
        )
        assessment_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "safety.assessment_add",
            "risk_assessment",
            assessment_id,
            {"code": assessment_code, "production": production_code, "venue": venue_code},
        )
    return _assessment_view(conn, assessment_id)


def list_assessments(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    production_code: str | None = None,
    venue_code: str | None = None,
) -> list[dict[str, Any]]:
    """List assessments, optionally filtered by status or scope."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        _choice(status, ASSESSMENT_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(int(productions.get_production(conn, production_code)["id"]))
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM risk_assessments {where} ORDER BY code", params).fetchall()
    return [_assessment_view(conn, int(row["id"])) for row in rows]


def _approval_blockers(conn: sqlite3.Connection, assessment_id: int) -> list[str]:
    hazards = list_hazards(conn, assessment_id=assessment_id)
    blockers: list[str] = []
    if not hazards:
        blockers.append("the assessment has no hazards")
    for hazard in hazards:
        if hazard["status"] != "open":
            continue
        band = str(hazard["residual_band"])
        if band == "extreme":
            blockers.append(
                f"hazard #{hazard['id']} ({hazard['category']}) is open with"
                f" extreme residual risk {hazard['residual_score']}"
            )
        elif band == "high" and not str(hazard["controls"]).strip():
            blockers.append(
                f"hazard #{hazard['id']} ({hazard['category']}) is open, high"
                " residual risk, with no controls recorded"
            )
    return blockers


def set_assessment_status(
    conn: sqlite3.Connection,
    actor: str,
    assessment_id: int,
    status: str,
    *,
    note: str = "",
    on: str | None = None,
) -> dict[str, Any]:
    """Move an assessment through its lifecycle, enforcing the gates."""
    _choice(status, ASSESSMENT_STATUSES, "status")
    with mutate(conn):
        assessment = _assessment_view(conn, assessment_id)
        current = str(assessment["status"])
        if status not in ASSESSMENT_TRANSITIONS[current]:
            raise StateError(
                f"assessment {assessment['code']} is {current}; it cannot become {status}",
                code="assessment_state",
            )
        decision_note = clean_text(note, "note", max_length=500, allow_empty=True)
        if status == "rejected" and not decision_note:
            raise ValidationError("rejecting an assessment requires a note", code="note_required")
        if status == "approved":
            blockers = _approval_blockers(conn, assessment_id)
            if blockers:
                raise ConflictError(
                    "approval blocked: " + "; ".join(blockers), code="approval_blocked"
                )
        decided_on = parse_date(on, "on").isoformat() if on else date.today().isoformat()
        if (
            status == "expired"
            and assessment["review_due_on"]
            and decided_on < str(assessment["review_due_on"])
        ):
            raise StateError(
                f"assessment {assessment['code']} is not due for review until"
                f" {assessment['review_due_on']}; supersede it instead of expiring",
                code="assessment_not_due",
            )
        if status == "approved":
            conn.execute(
                "UPDATE risk_assessments SET status = ?, approved_on = ?,"
                " approved_by = ?, decision_note = ? WHERE id = ?",
                (status, decided_on, actor, decision_note, assessment_id),
            )
        else:
            conn.execute(
                "UPDATE risk_assessments SET status = ?, decision_note = ? WHERE id = ?",
                (status, decision_note, assessment_id),
            )
        audit.record(
            conn,
            actor,
            "safety.assessment_status",
            "risk_assessment",
            assessment_id,
            {"from": current, "to": status},
        )
    return _assessment_view(conn, assessment_id)


# ----------------------------------------------------------------- hazards


def _hazard_view(conn: sqlite3.Connection, hazard_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT h.*, a.code AS assessment_code, a.status AS assessment_status,
               p.code AS owner_code, p.name AS owner_name,
               (SELECT COUNT(*) FROM corrective_actions ca
                 WHERE ca.hazard_id = h.id
                   AND ca.status IN ('open', 'in_progress')) AS open_action_count
          FROM hazards h
          JOIN risk_assessments a ON a.id = h.assessment_id
          LEFT JOIN people p ON p.id = h.owner_person_id
         WHERE h.id = ?
        """,
        (hazard_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"hazard #{hazard_id} not found", code="hazard_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    score, band = _scores(int(result["likelihood"]), int(result["severity"]))
    result["inherent_score"] = score
    result["inherent_band"] = band
    if result["residual_likelihood"] is not None:
        residual_score, residual_band = _scores(
            int(result["residual_likelihood"]), int(result["residual_severity"])
        )
    else:
        # Unassessed residual risk is treated as the inherent risk: no
        # controls have been shown to bring it down yet.
        residual_score, residual_band = score, band
    result["residual_score"] = residual_score
    result["residual_band"] = residual_band
    result["residual_assessed"] = result["residual_likelihood"] is not None
    return result


def get_hazard(conn: sqlite3.Connection, hazard_id: int) -> dict[str, Any]:
    """Fetch one hazard with inherent and residual scores."""
    return _hazard_view(conn, hazard_id)


def add_hazard(
    conn: sqlite3.Connection,
    actor: str,
    *,
    assessment_id: int,
    category: str,
    description: str,
    likelihood: int,
    severity: int,
    who_at_risk: str = "",
    controls: str = "",
    residual_likelihood: int | None = None,
    residual_severity: int | None = None,
    owner_code: str | None = None,
) -> dict[str, Any]:
    """Record a hazard on a draft or in-review assessment."""
    _choice(category, HAZARD_CATEGORIES, "category")
    _scores(likelihood, severity)
    _residual_check(likelihood, severity, residual_likelihood, residual_severity)
    with mutate(conn):
        assessment = _assessment_view(conn, assessment_id)
        if assessment["status"] not in ("draft", "in_review"):
            raise StateError(
                f"assessment {assessment['code']} is {assessment['status']};"
                " hazards can only be added while draft or in review",
                code="assessment_state",
            )
        owner_id = int(people.get_person(conn, owner_code)["id"]) if owner_code else None
        cursor = conn.execute(
            "INSERT INTO hazards (assessment_id, category, description, who_at_risk,"
            " likelihood, severity, controls, residual_likelihood,"
            " residual_severity, owner_person_id) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                assessment_id,
                category,
                clean_text(description, "description", max_length=500),
                clean_text(who_at_risk, "who_at_risk", allow_empty=True),
                likelihood,
                severity,
                clean_text(controls, "controls", max_length=1000, allow_empty=True),
                residual_likelihood,
                residual_severity,
                owner_id,
            ),
        )
        hazard_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "safety.hazard_add",
            "hazard",
            hazard_id,
            {"assessment": assessment_id, "category": category},
        )
    return _hazard_view(conn, hazard_id)


def list_hazards(
    conn: sqlite3.Connection,
    *,
    assessment_id: int | None = None,
    status: str | None = None,
    category: str | None = None,
    band: str | None = None,
) -> list[dict[str, Any]]:
    """List hazards, optionally filtered; ``band`` matches residual band."""
    clauses: list[str] = []
    params: list[Any] = []
    if assessment_id is not None:
        exists = conn.execute(
            "SELECT id FROM risk_assessments WHERE id = ?", (assessment_id,)
        ).fetchone()
        if exists is None:
            raise NotFoundError(
                f"risk assessment #{assessment_id} not found",
                code="assessment_not_found",
            )
        clauses.append("assessment_id = ?")
        params.append(assessment_id)
    if status is not None:
        _choice(status, HAZARD_STATUSES, "status")
        clauses.append("status = ?")
        params.append(status)
    if category is not None:
        _choice(category, HAZARD_CATEGORIES, "category")
        clauses.append("category = ?")
        params.append(category)
    if band is not None:
        _choice(band, BANDS, "band")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT id FROM hazards {where} ORDER BY id", params).fetchall()
    hazards = [_hazard_view(conn, int(row["id"])) for row in rows]
    if band is not None:
        hazards = [hazard for hazard in hazards if hazard["residual_band"] == band]
    return hazards


def reassess_hazard(
    conn: sqlite3.Connection,
    actor: str,
    hazard_id: int,
    *,
    residual_likelihood: int,
    residual_severity: int,
    controls: str | None = None,
) -> dict[str, Any]:
    """Record residual scores (and optionally new controls) for a hazard."""
    with mutate(conn):
        hazard = _hazard_view(conn, hazard_id)
        if hazard["assessment_status"] not in ("draft", "in_review"):
            raise StateError(
                f"assessment {hazard['assessment_code']} is {hazard['assessment_status']};"
                " residual scores are frozen outside draft/in review",
                code="assessment_state",
            )
        if hazard["status"] == "closed":
            raise StateError(f"hazard #{hazard_id} is closed", code="hazard_state")
        _residual_check(
            int(hazard["likelihood"]),
            int(hazard["severity"]),
            residual_likelihood,
            residual_severity,
        )
        new_controls = (
            clean_text(controls, "controls", max_length=1000, allow_empty=True)
            if controls is not None
            else str(hazard["controls"])
        )
        conn.execute(
            "UPDATE hazards SET residual_likelihood = ?, residual_severity = ?,"
            " controls = ? WHERE id = ?",
            (residual_likelihood, residual_severity, new_controls, hazard_id),
        )
        audit.record(
            conn,
            actor,
            "safety.hazard_reassess",
            "hazard",
            hazard_id,
            {"residual": f"{residual_likelihood}x{residual_severity}"},
        )
    return _hazard_view(conn, hazard_id)


HAZARD_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("mitigated", "accepted", "closed"),
    "mitigated": ("accepted", "closed", "open"),
    "accepted": ("closed", "open"),
    "closed": ("open",),
}


def set_hazard_status(
    conn: sqlite3.Connection,
    actor: str,
    hazard_id: int,
    status: str,
    *,
    note: str = "",
) -> dict[str, Any]:
    """Move a hazard: mitigate, accept (with a note), close or reopen."""
    _choice(status, HAZARD_STATUSES, "status")
    with mutate(conn):
        hazard = _hazard_view(conn, hazard_id)
        current = str(hazard["status"])
        if status not in HAZARD_TRANSITIONS[current]:
            raise StateError(
                f"hazard #{hazard_id} is {current}; it cannot become {status}",
                code="hazard_state",
            )
        clean_note = clean_text(note, "note", max_length=500, allow_empty=True)
        if status == "mitigated":
            if not hazard["residual_assessed"]:
                raise StateError(
                    f"hazard #{hazard_id} has no residual scores; reassess it"
                    " before calling it mitigated",
                    code="hazard_unassessed",
                )
            if not str(hazard["controls"]).strip():
                raise StateError(
                    f"hazard #{hazard_id} has no controls recorded",
                    code="hazard_no_controls",
                )
        if status == "accepted" and not clean_note:
            raise ValidationError(
                "accepting a hazard requires a note saying who accepts the risk",
                code="note_required",
            )
        if (
            status == "closed"
            and current == "open"
            and hazard["residual_band"]
            in (
                "high",
                "extreme",
            )
        ):
            raise StateError(
                f"hazard #{hazard_id} is open with {hazard['residual_band']} residual"
                " risk; mitigate or accept it before closing",
                code="hazard_state",
            )
        conn.execute(
            "UPDATE hazards SET status = ?, acceptance_note = ? WHERE id = ?",
            (
                status,
                clean_note if status == "accepted" else str(hazard["acceptance_note"]),
                hazard_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "safety.hazard_status",
            "hazard",
            hazard_id,
            {"from": current, "to": status},
        )
    return _hazard_view(conn, hazard_id)


# ------------------------------------------------------- corrective actions


def _action_view(
    conn: sqlite3.Connection, action_id: int, *, as_of: date | None = None
) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT ca.*, h.category AS hazard_category,
               a.code AS assessment_code,
               p.code AS assignee_code, p.name AS assignee_name
          FROM corrective_actions ca
          JOIN hazards h ON h.id = ca.hazard_id
          JOIN risk_assessments a ON a.id = h.assessment_id
          LEFT JOIN people p ON p.id = ca.assignee_person_id
         WHERE ca.id = ?
        """,
        (action_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"corrective action #{action_id} not found", code="action_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    overdue = (
        as_of is not None
        and result["status"] in ("open", "in_progress")
        and parse_date(str(result["due_on"])) < as_of
    )
    result["overdue"] = overdue
    result["effective_status"] = "overdue" if overdue else result["status"]
    result["days_overdue"] = (
        (as_of - parse_date(str(result["due_on"]))).days if overdue and as_of else 0
    )
    return result


def get_action(
    conn: sqlite3.Connection, action_id: int, *, as_of: str | None = None
) -> dict[str, Any]:
    """Fetch one corrective action, deriving overdue against ``as_of``."""
    return _action_view(conn, action_id, as_of=parse_date(as_of, "as_of") if as_of else None)


def add_action(
    conn: sqlite3.Connection,
    actor: str,
    *,
    hazard_id: int,
    description: str,
    due_on: str,
    assignee_code: str | None = None,
    priority: str = "medium",
) -> dict[str, Any]:
    """Raise a corrective action against a hazard that is not closed."""
    _choice(priority, ACTION_PRIORITIES, "priority")
    with mutate(conn):
        hazard = _hazard_view(conn, hazard_id)
        if hazard["status"] == "closed":
            raise StateError(
                f"hazard #{hazard_id} is closed; reopen it before adding actions",
                code="hazard_state",
            )
        due = parse_date(due_on, "due_on").isoformat()
        assignee_id = int(people.get_person(conn, assignee_code)["id"]) if assignee_code else None
        cursor = conn.execute(
            "INSERT INTO corrective_actions (hazard_id, description,"
            " assignee_person_id, priority, due_on) VALUES (?, ?, ?, ?, ?)",
            (
                hazard_id,
                clean_text(description, "description", max_length=500),
                assignee_id,
                priority,
                due,
            ),
        )
        action_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "safety.action_add",
            "corrective_action",
            action_id,
            {"hazard": hazard_id, "due_on": due, "priority": priority},
        )
    return _action_view(conn, action_id)


def list_actions(
    conn: sqlite3.Connection,
    *,
    hazard_id: int | None = None,
    status: str | None = None,
    assignee_code: str | None = None,
    as_of: str | None = None,
    overdue_only: bool = False,
) -> list[dict[str, Any]]:
    """List corrective actions; ``overdue_only`` needs an ``as_of`` date."""
    if overdue_only and as_of is None:
        raise ValidationError("overdue filtering requires as_of", code="as_of_required")
    clauses: list[str] = []
    params: list[Any] = []
    if hazard_id is not None:
        _hazard_view(conn, hazard_id)
        clauses.append("ca.hazard_id = ?")
        params.append(hazard_id)
    if status is not None:
        _choice(status, ACTION_STATUSES, "status")
        clauses.append("ca.status = ?")
        params.append(status)
    if assignee_code is not None:
        clauses.append("ca.assignee_person_id = ?")
        params.append(int(people.get_person(conn, assignee_code)["id"]))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT ca.id FROM corrective_actions ca {where}" " ORDER BY ca.due_on, ca.id",
        params,
    ).fetchall()
    moment = parse_date(as_of, "as_of") if as_of else None
    actions = [_action_view(conn, int(row["id"]), as_of=moment) for row in rows]
    if overdue_only:
        actions = [action for action in actions if action["overdue"]]
    return actions


def _action_transition(
    conn: sqlite3.Connection,
    actor: str,
    action_id: int,
    *,
    allowed_from: tuple[str, ...],
    target: str,
    updates: dict[str, Any],
    detail: dict[str, Any] | None = None,
    guard: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's action checks against the
    # action as read inside the write transaction and returns the
    # column updates, replacing ``updates``.
    with mutate(conn):
        action = _action_view(conn, action_id)
        if guard is not None:
            updates = guard(action)
        if action["status"] not in allowed_from:
            raise StateError(
                f"corrective action #{action_id} is {action['status']};"
                f" it cannot become {target}",
                code="action_state",
            )
        assignments = (
            ", "
            + records.assignments_sql(
                updates,
                frozenset(
                    {
                        "completed_by",
                        "completed_on",
                        "completion_note",
                        "verified_by",
                        "verified_on",
                    }
                ),
            )
            if updates
            else ""
        )
        conn.execute(
            f"UPDATE corrective_actions SET status = ?{assignments} WHERE id = ?",
            (target, *updates.values(), action_id),
        )
        audit.record(
            conn,
            actor,
            f"safety.action_{target}",
            "corrective_action",
            action_id,
            detail or {},
        )
    return _action_view(conn, action_id)


def start_action(conn: sqlite3.Connection, actor: str, action_id: int) -> dict[str, Any]:
    """Mark an open corrective action in progress."""
    return _action_transition(
        conn,
        actor,
        action_id,
        allowed_from=("open",),
        target="in_progress",
        updates={},
    )


def complete_action(
    conn: sqlite3.Connection,
    actor: str,
    action_id: int,
    *,
    note: str,
    on: str | None = None,
) -> dict[str, Any]:
    """Complete an action; a note saying what was done is required."""
    completion_note = clean_text(note, "note", max_length=500, allow_empty=True)
    if not completion_note:
        raise ValidationError(
            "completing a corrective action requires a note", code="note_required"
        )
    completed_on = parse_date(on, "on").isoformat() if on else date.today().isoformat()
    return _action_transition(
        conn,
        actor,
        action_id,
        allowed_from=("open", "in_progress"),
        target="done",
        updates={
            "completed_on": completed_on,
            "completed_by": actor,
            "completion_note": completion_note,
        },
    )


def verify_action(
    conn: sqlite3.Connection,
    actor: str,
    action_id: int,
    *,
    on: str | None = None,
) -> dict[str, Any]:
    """Verify a completed action; the completer may not verify their own."""

    def guard(action: dict[str, Any]) -> dict[str, Any]:
        if action["status"] != "done":
            raise StateError(
                f"corrective action #{action_id} is {action['status']};"
                " only a done action can be verified",
                code="action_state",
            )
        if actor.strip().casefold() == str(action["completed_by"]).strip().casefold():
            raise ConflictError(
                f"{actor} completed action #{action_id} and cannot verify it;"
                " verification needs a second pair of eyes",
                code="self_verification",
            )
        verified_on = parse_date(on, "on").isoformat() if on else date.today().isoformat()
        if verified_on < str(action["completed_on"]):
            raise ValidationError("verification cannot predate completion", code="bad_date_range")
        return {"verified_on": verified_on, "verified_by": actor}

    guard(_action_view(conn, action_id))
    return _action_transition(
        conn,
        actor,
        action_id,
        allowed_from=("done",),
        target="verified",
        updates={},
        guard=guard,
    )


def cancel_action(
    conn: sqlite3.Connection, actor: str, action_id: int, *, note: str = ""
) -> dict[str, Any]:
    """Cancel an open or in-progress action, recording why in the audit."""
    return _action_transition(
        conn,
        actor,
        action_id,
        allowed_from=("open", "in_progress"),
        target="cancelled",
        updates={"completion_note": clean_text(note, "note", max_length=500, allow_empty=True)},
        detail={"note": note},
    )


# -------------------------------------------------------------- inspections


def _inspection_view(conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, v.code AS venue_code, st.code AS stage_code
          FROM safety_inspections i
          JOIN venues v ON v.id = i.venue_id
          LEFT JOIN stages st ON st.id = i.stage_id
         WHERE i.id = ?
        """,
        (inspection_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"inspection #{inspection_id} not found", code="inspection_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def get_inspection(conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
    """Fetch one safety inspection."""
    return _inspection_view(conn, inspection_id)


def add_inspection(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    kind: str,
    performed_on: str,
    next_due_on: str,
    result: str,
    stage_code: str | None = None,
    inspector_name: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Record an inspection of a venue (or one of its stages)."""
    _choice(kind, INSPECTION_KINDS, "kind")
    _choice(result, INSPECTION_RESULTS, "result")
    performed = parse_date(performed_on, "performed_on")
    next_due = parse_date(next_due_on, "next_due_on")
    if next_due <= performed:
        raise ValidationError("next_due_on must be after performed_on", code="bad_date_range")
    clean_note = clean_text(note, "note", max_length=500, allow_empty=True)
    if result == "fail" and not clean_note:
        raise ValidationError(
            "a failed inspection requires a note saying what failed",
            code="note_required",
        )
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        stage_id = int(venues.get_stage(conn, venue_code, stage_code)["id"]) if stage_code else None
        cursor = conn.execute(
            "INSERT INTO safety_inspections (venue_id, stage_id, kind,"
            " performed_on, next_due_on, result, inspector_name, note)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                int(venue["id"]),
                stage_id,
                kind,
                performed.isoformat(),
                next_due.isoformat(),
                result,
                clean_text(inspector_name, "inspector_name", allow_empty=True),
                clean_note,
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "safety.inspection_add",
            "safety_inspection",
            inspection_id,
            {"venue": venue_code, "kind": kind, "result": result},
        )
    return _inspection_view(conn, inspection_id)


def list_inspections(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    kind: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """List inspections, newest performed first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("i.venue_id = ?")
        params.append(int(venues.get_venue(conn, venue_code)["id"]))
    if kind is not None:
        _choice(kind, INSPECTION_KINDS, "kind")
        clauses.append("i.kind = ?")
        params.append(kind)
    if result is not None:
        _choice(result, INSPECTION_RESULTS, "result")
        clauses.append("i.result = ?")
        params.append(result)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT i.id FROM safety_inspections i {where}" " ORDER BY i.performed_on DESC, i.id DESC",
        params,
    ).fetchall()
    return [_inspection_view(conn, int(row["id"])) for row in rows]


def _current_inspections(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Latest inspection per (venue, stage, kind) — the one in force."""
    rows = conn.execute(
        """
        SELECT i.id FROM safety_inspections i
         WHERE i.id = (
               SELECT j.id FROM safety_inspections j
                WHERE j.venue_id = i.venue_id AND j.kind = i.kind
                  AND j.stage_id IS i.stage_id
                ORDER BY j.performed_on DESC, j.id DESC LIMIT 1)
         ORDER BY i.next_due_on, i.id
        """
    ).fetchall()
    return [_inspection_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ report


def compliance_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    due_within_days: int = 30,
) -> dict[str, Any]:
    """The safety officer's picture as of a date.

    Counts assessments by status and open hazards by residual band,
    lists overdue corrective actions, splits the inspections currently
    in force into overdue and due-within-the-window, flags approved
    assessments past their review date, and names venues with no
    currently-valid passing inspection of any kind.
    """
    moment = parse_date(as_of, "as_of")
    bounded_int(due_within_days, "due_within_days", minimum=0, maximum=730)
    by_status = {status: 0 for status in ASSESSMENT_STATUSES}
    for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM risk_assessments GROUP BY status"
    ).fetchall():
        by_status[str(row["status"])] = int(row["n"])
    open_by_band = {band: 0 for band in BANDS}
    for hazard in list_hazards(conn, status="open"):
        open_by_band[str(hazard["residual_band"])] += 1
    overdue_actions = list_actions(conn, as_of=as_of, overdue_only=True)
    current = _current_inspections(conn)
    inspections_overdue: list[dict[str, Any]] = []
    inspections_due_soon: list[dict[str, Any]] = []
    horizon = moment + timedelta(days=due_within_days)
    for inspection in current:
        due = parse_date(str(inspection["next_due_on"]))
        entry = dict(inspection)
        entry["days_until_due"] = (due - moment).days
        if due < moment:
            inspections_overdue.append(entry)
        elif due <= horizon:
            inspections_due_soon.append(entry)
    review_overdue = [
        assessment
        for assessment in list_assessments(conn, status="approved")
        if assessment["review_due_on"] and parse_date(str(assessment["review_due_on"])) < moment
    ]
    venues_without_pass: list[dict[str, Any]] = []
    for venue in venues.list_venues(conn):
        valid = conn.execute(
            "SELECT COUNT(*) AS n FROM safety_inspections"
            " WHERE venue_id = ? AND result IN ('pass', 'pass_with_actions')"
            " AND next_due_on >= ?",
            (int(venue["id"]), moment.isoformat()),
        ).fetchone()
        if valid is None or int(valid["n"]) == 0:
            venues_without_pass.append(
                {
                    "venue_code": venue["code"],
                    "venue_name": venue["name"],
                    "venue_status": venue["status"],
                }
            )
    return {
        "as_of": moment.isoformat(),
        "due_within_days": due_within_days,
        "assessments_by_status": by_status,
        "open_hazards_by_band": open_by_band,
        "overdue_actions": overdue_actions,
        "inspections_overdue": inspections_overdue,
        "inspections_due_soon": inspections_due_soon,
        "assessments_review_overdue": review_overdue,
        "venues_without_current_pass": venues_without_pass,
    }
