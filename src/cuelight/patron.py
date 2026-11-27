"""Patron services: complaints, compliments, enquiries and incidents.

Every message from the audience becomes a **case** with a reference
(``PS-0001``), a kind (complaint, compliment, enquiry, incident,
access issue), a category, the channel it arrived on, and a severity.
Severity sets the service-level clocks: a first response is due within
4/24/72/120 hours and a resolution within 48/120/336/720 hours for
critical/high/normal/low. The clocks are computed when the case opens
and recomputed (tightened) when it is escalated, so a breach is a
fact in the data rather than an opinion in a meeting.

A case walks ``open -> acknowledged -> in_progress -> resolved ->
closed``. Acknowledging or sending a response stamps the first
response; resolving requires a written summary and an explicit
compensation decision (a kind and an amount that agree with each
other, or neither); closing may record a 1-5 satisfaction score. A
resolved or closed case can be **reopened** within thirty days, which
restarts the resolution clock and counts the reopening, so repeat
failures stay visible. Open cases that breach either clock are
escalated one severity step by the sweep, exactly once per breach
window, and every step lands on the case timeline as an event.

Cases may be tied to the performance the patron attended and to a
box-office order reference. A second open case from the same email
about the same performance and category is refused as a probable
duplicate unless the caller insists. Reports cover SLA compliance,
ageing of the open queue, workload per assignee, compensation paid,
and the split by production, category and kind.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, people, records
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    clean_email,
    clean_text,
    format_datetime,
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

CASE_KINDS = ("complaint", "compliment", "enquiry", "incident", "access_issue")
CASE_CATEGORIES = (
    "box_office",
    "seating",
    "facilities",
    "performance",
    "staff",
    "access",
    "pricing",
    "other",
)
CASE_CHANNELS = ("email", "phone", "in_person", "social", "letter")
SEVERITIES = ("low", "normal", "high", "critical")
CASE_STATUSES = ("open", "acknowledged", "in_progress", "resolved", "closed")
COMPENSATION_KINDS = ("none", "voucher", "refund", "credit", "gift")
EVENT_KINDS = ("note", "response", "assignment", "escalation", "status")

FIRST_RESPONSE_HOURS = {"critical": 4, "high": 24, "normal": 72, "low": 120}
RESOLUTION_HOURS = {"critical": 48, "high": 120, "normal": 336, "low": 720}
REOPEN_WINDOW_DAYS = 30
OPEN_STATUSES = ("open", "acknowledged", "in_progress")


def _moment(value: str, field: str = "at") -> datetime:
    return parse_datetime(value, field)


def _dues(opened: datetime, severity: str) -> tuple[str, str]:
    first = opened + timedelta(hours=FIRST_RESPONSE_HOURS[severity])
    resolution = opened + timedelta(hours=RESOLUTION_HOURS[severity])
    return format_datetime(first), format_datetime(resolution)


# ------------------------------------------------------------------- cases


def _case_view(conn: sqlite3.Connection, case_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT pc.*, pf.starts_at AS curtain, pr.code AS production_code,
               pe.code AS assignee_code, pe.name AS assignee_name,
               (SELECT COUNT(*) FROM patron_case_events e
                 WHERE e.case_id = pc.id) AS event_count
          FROM patron_cases pc
          LEFT JOIN performances pf ON pf.id = pc.performance_id
          LEFT JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN people pe ON pe.id = pc.assignee_person_id
         WHERE pc.id = ?
        """,
        (case_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"patron case #{case_id} does not exist", code="case_not_found")
    view["is_open"] = view["status"] in OPEN_STATUSES
    view["first_response_met"] = (
        None
        if view["first_responded_at"] is None
        else view["first_responded_at"] <= view["first_response_due"]
    )
    view["resolution_met"] = (
        None if view["resolved_at"] is None else view["resolved_at"] <= view["resolution_due"]
    )
    return view


def get_case(conn: sqlite3.Connection, reference: str) -> dict[str, Any]:
    """Fetch one case by its ``PS-0001`` reference (or numeric id)."""
    text = reference.strip().upper()
    if text.isdigit():
        return _case_view(conn, int(text))
    row = conn.execute("SELECT id FROM patron_cases WHERE reference = ?", (text,)).fetchone()
    if row is None:
        raise NotFoundError(f"patron case {text} does not exist", code="case_not_found")
    return _case_view(conn, int(row["id"]))


def _event(
    conn: sqlite3.Connection, case_id: int, kind: str, body: str, at: datetime, author: str
) -> None:
    conn.execute(
        "INSERT INTO patron_case_events (case_id, kind, body, at, author)"
        " VALUES (?, ?, ?, ?, ?)",
        (case_id, kind, body, format_datetime(at), author),
    )


def add_case(
    conn: sqlite3.Connection,
    actor: str,
    *,
    kind: str,
    category: str,
    channel: str,
    patron_name: str,
    patron_email: str,
    subject: str,
    detail: str = "",
    severity: str = "normal",
    performance_id: int | None = None,
    order_reference: str = "",
    opened_at: str,
    allow_duplicate: bool = False,
) -> dict[str, Any]:
    """Open a patron case and start its SLA clocks."""
    kind = _choice(kind, CASE_KINDS, "kind")
    category = _choice(category, CASE_CATEGORIES, "category")
    channel = _choice(channel, CASE_CHANNELS, "channel")
    severity = _choice(severity, SEVERITIES, "severity")
    if kind == "compliment" and severity in ("high", "critical"):
        raise ValidationError(
            "a compliment cannot carry high or critical severity", code="bad_severity"
        )
    if kind == "incident" and severity == "low":
        raise ValidationError("an incident cannot be low severity", code="bad_severity")
    email = clean_email(patron_email, "patron_email")
    opened = _moment(opened_at, "opened_at")
    with mutate(conn):
        if performance_id is not None:
            found = conn.execute(
                "SELECT id FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if found is None:
                raise NotFoundError(
                    f"performance #{performance_id} does not exist", code="performance_not_found"
                )
        if not allow_duplicate:
            duplicate = conn.execute(
                "SELECT reference FROM patron_cases WHERE patron_email = ?"
                " AND category = ? AND performance_id IS ?"
                " AND status IN ('open', 'acknowledged', 'in_progress')"
                " ORDER BY id LIMIT 1",
                (email, category, performance_id),
            ).fetchone()
            if duplicate is not None:
                raise ConflictError(
                    f"{email} already has open case {duplicate['reference']}"
                    f" for {category} on this performance",
                    code="probable_duplicate",
                )
        first_due, resolution_due = _dues(opened, severity)
        cursor = conn.execute(
            "INSERT INTO patron_cases (reference, kind, category, channel,"
            " patron_name, patron_email, subject, detail, severity, status,"
            " performance_id, order_reference, opened_at, first_response_due,"
            " resolution_due) VALUES ('', ?, ?, ?, ?, ?, ?, ?, ?, 'open',"
            " ?, ?, ?, ?, ?)",
            (
                kind,
                category,
                channel,
                clean_text(patron_name, "patron_name"),
                email,
                clean_text(subject, "subject"),
                clean_text(detail, "detail", max_length=2000, allow_empty=True),
                severity,
                performance_id,
                clean_text(order_reference, "order_reference", max_length=60, allow_empty=True),
                format_datetime(opened),
                first_due,
                resolution_due,
            ),
        )
        case_id = int(cursor.lastrowid or 0)
        reference = f"PS-{case_id:04d}"
        conn.execute("UPDATE patron_cases SET reference = ? WHERE id = ?", (reference, case_id))
        _event(conn, case_id, "status", f"opened via {channel}", opened, actor)
        audit.record(
            conn,
            actor,
            "patron.case_open",
            "patron_case",
            case_id,
            {"reference": reference, "kind": kind, "severity": severity},
        )
    return _case_view(conn, case_id)


def list_cases(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    category: str | None = None,
    severity: str | None = None,
    assignee_code: str | None = None,
    performance_id: int | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """List cases, most urgent first (earliest resolution deadline)."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("pc.status = ?")
        params.append(_choice(status, CASE_STATUSES, "status"))
    if open_only:
        clauses.append("pc.status IN ('open', 'acknowledged', 'in_progress')")
    if kind is not None:
        clauses.append("pc.kind = ?")
        params.append(_choice(kind, CASE_KINDS, "kind"))
    if category is not None:
        clauses.append("pc.category = ?")
        params.append(_choice(category, CASE_CATEGORIES, "category"))
    if severity is not None:
        clauses.append("pc.severity = ?")
        params.append(_choice(severity, SEVERITIES, "severity"))
    if assignee_code is not None:
        person = people.get_person(conn, assignee_code)
        clauses.append("pc.assignee_person_id = ?")
        params.append(person["id"])
    if performance_id is not None:
        clauses.append("pc.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT pc.id FROM patron_cases pc {where}
         ORDER BY pc.status IN ('resolved', 'closed'), pc.resolution_due, pc.id
        """,
        params,
    ).fetchall()
    return [_case_view(conn, int(row["id"])) for row in rows]


def assign_case(
    conn: sqlite3.Connection, actor: str, case_id: int, *, person_code: str, at: str
) -> dict[str, Any]:
    """Assign (or reassign) an open case to an active staff member."""
    with mutate(conn):
        case = _case_view(conn, case_id)
        if case["status"] == "closed":
            raise StateError(f"case {case['reference']} is closed", code="case_closed")
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(
                f"{person['code']} is not an active staff member", code="person_inactive"
            )
        moment = _moment(at)
        if format_datetime(moment) < case["opened_at"]:
            raise ValidationError("assignment cannot predate the case opening", code="bad_time")
        conn.execute(
            "UPDATE patron_cases SET assignee_person_id = ? WHERE id = ?",
            (person["id"], case_id),
        )
        _event(conn, case_id, "assignment", f"assigned to {person['code']}", moment, actor)
        audit.record(
            conn,
            actor,
            "patron.case_assign",
            "patron_case",
            case_id,
            {"assignee": person["code"]},
        )
    return _case_view(conn, case_id)


def _transition(
    conn: sqlite3.Connection,
    actor: str,
    case_id: int,
    *,
    from_statuses: tuple[str, ...],
    to_status: str,
    at: str,
    body: str,
    action: str,
    extra: dict[str, Any] | None = None,
    guard: Callable[[dict[str, Any]], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    # ``guard`` re-runs the caller's case checks against the case
    # as read inside the write transaction and returns the extra
    # column updates, replacing ``extra``.
    with mutate(conn):
        case = _case_view(conn, case_id)
        guarded = guard(case) if guard is not None else None
        if case["status"] not in from_statuses:
            raise StateError(
                f"case {case['reference']} is {case['status']};" f" it cannot become {to_status}",
                code="bad_transition",
            )
        moment = _moment(at)
        if format_datetime(moment) < case["opened_at"]:
            raise ValidationError("the change cannot predate the case opening", code="bad_time")
        updates = guarded if guarded is not None else (extra or {})
        assignments = (
            ", "
            + records.assignments_sql(
                updates,
                frozenset(
                    {
                        "closed_at",
                        "compensation_cents",
                        "compensation_kind",
                        "first_responded_at",
                        "resolution_summary",
                        "resolved_at",
                        "satisfaction_score",
                    }
                ),
            )
            if updates
            else ""
        )
        conn.execute(
            f"UPDATE patron_cases SET status = ?{assignments} WHERE id = ?",
            (to_status, *updates.values(), case_id),
        )
        _event(conn, case_id, "status", body, moment, actor)
        audit.record(conn, actor, action, "patron_case", case_id, {"status": to_status})
    return _case_view(conn, case_id)


def acknowledge_case(
    conn: sqlite3.Connection, actor: str, case_id: int, *, at: str
) -> dict[str, Any]:
    """Acknowledge an open case, stamping the first response."""

    def guard(case: dict[str, Any]) -> dict[str, Any]:
        extra: dict[str, Any] = {}
        if case["first_responded_at"] is None:
            extra["first_responded_at"] = format_datetime(_moment(at))
        return extra

    guard(_case_view(conn, case_id))
    return _transition(
        conn,
        actor,
        case_id,
        from_statuses=("open",),
        to_status="acknowledged",
        at=at,
        body="acknowledged",
        action="patron.case_acknowledge",
        guard=guard,
    )


def start_case(conn: sqlite3.Connection, actor: str, case_id: int, *, at: str) -> dict[str, Any]:
    """Move an acknowledged (or freshly opened) case into progress."""
    return _transition(
        conn,
        actor,
        case_id,
        from_statuses=("open", "acknowledged"),
        to_status="in_progress",
        at=at,
        body="work started",
        action="patron.case_start",
    )


def add_event(
    conn: sqlite3.Connection,
    actor: str,
    case_id: int,
    *,
    kind: str,
    body: str,
    at: str,
) -> dict[str, Any]:
    """Add a note or a patron-facing response to the case timeline.

    The first response stamps the first-response clock; notes do not.
    """
    kind = _choice(kind, ("note", "response"), "kind")
    with mutate(conn):
        case = _case_view(conn, case_id)
        if case["status"] == "closed":
            raise StateError(f"case {case['reference']} is closed", code="case_closed")
        moment = _moment(at)
        if format_datetime(moment) < case["opened_at"]:
            raise ValidationError("the event cannot predate the case opening", code="bad_time")
        text = clean_text(body, "body", max_length=2000)
        _event(conn, case_id, kind, text, moment, actor)
        if kind == "response" and case["first_responded_at"] is None:
            conn.execute(
                "UPDATE patron_cases SET first_responded_at = ? WHERE id = ?",
                (format_datetime(moment), case_id),
            )
        audit.record(conn, actor, f"patron.case_{kind}", "patron_case", case_id, {"kind": kind})
    return _case_view(conn, case_id)


def list_events(conn: sqlite3.Connection, case_id: int) -> list[dict[str, Any]]:
    """The full timeline of one case, oldest first."""
    _case_view(conn, case_id)
    rows = conn.execute(
        "SELECT * FROM patron_case_events WHERE case_id = ? ORDER BY at, id",
        (case_id,),
    ).fetchall()
    return rows_list(rows)


def escalate_case(
    conn: sqlite3.Connection, actor: str, case_id: int, *, at: str, reason: str = ""
) -> dict[str, Any]:
    """Raise severity one step and tighten both SLA clocks."""
    with mutate(conn):
        case = _case_view(conn, case_id)
        if not case["is_open"]:
            raise StateError(
                f"case {case['reference']} is {case['status']}; only open cases escalate",
                code="bad_transition",
            )
        index = SEVERITIES.index(case["severity"])
        if index == len(SEVERITIES) - 1:
            raise StateError(
                f"case {case['reference']} is already critical", code="already_critical"
            )
        moment = _moment(at)
        severity = SEVERITIES[index + 1]
        opened = parse_datetime(case["opened_at"], "opened_at")
        first_due, resolution_due = _dues(opened, severity)
        note = clean_text(reason, "reason", max_length=500, allow_empty=True)
        conn.execute(
            "UPDATE patron_cases SET severity = ?, first_response_due = ?,"
            " resolution_due = ?, escalated_at = ? WHERE id = ?",
            (severity, first_due, resolution_due, format_datetime(moment), case_id),
        )
        _event(
            conn,
            case_id,
            "escalation",
            f"severity {case['severity']} -> {severity}" + (f": {note}" if note else ""),
            moment,
            actor,
        )
        audit.record(
            conn,
            actor,
            "patron.case_escalate",
            "patron_case",
            case_id,
            {"severity": severity},
        )
    return _case_view(conn, case_id)


def resolve_case(
    conn: sqlite3.Connection,
    actor: str,
    case_id: int,
    *,
    at: str,
    summary: str,
    compensation_kind: str = "none",
    compensation_cents: int = 0,
) -> dict[str, Any]:
    """Resolve an open case with a summary and a compensation decision."""
    compensation_kind = _choice(compensation_kind, COMPENSATION_KINDS, "compensation_kind")
    compensation_cents = bounded_int(
        compensation_cents, "compensation_cents", minimum=0, maximum=10_000_000
    )
    if (compensation_kind == "none") != (compensation_cents == 0):
        raise ValidationError(
            "compensation kind and amount must agree: both set or both empty",
            code="bad_compensation",
        )

    def guard(case: dict[str, Any]) -> dict[str, Any]:
        if case["kind"] == "compliment" and compensation_cents > 0:
            raise ValidationError(
                "a compliment is not compensated; record the thanks instead",
                code="bad_compensation",
            )
        moment = _moment(at)
        extra: dict[str, Any] = {
            "resolved_at": format_datetime(moment),
            "resolution_summary": clean_text(summary, "summary", max_length=2000),
            "compensation_kind": compensation_kind,
            "compensation_cents": compensation_cents,
        }
        if case["first_responded_at"] is None:
            extra["first_responded_at"] = format_datetime(moment)
        return extra

    guard(_case_view(conn, case_id))
    return _transition(
        conn,
        actor,
        case_id,
        from_statuses=OPEN_STATUSES,
        to_status="resolved",
        at=at,
        body="resolved",
        action="patron.case_resolve",
        guard=guard,
    )


def close_case(
    conn: sqlite3.Connection,
    actor: str,
    case_id: int,
    *,
    at: str,
    satisfaction_score: int | None = None,
) -> dict[str, Any]:
    """Close a resolved case, optionally recording satisfaction 1-5."""
    extra: dict[str, Any] = {"closed_at": format_datetime(_moment(at))}
    if satisfaction_score is not None:
        extra["satisfaction_score"] = bounded_int(
            satisfaction_score, "satisfaction_score", minimum=1, maximum=5
        )
    return _transition(
        conn,
        actor,
        case_id,
        from_statuses=("resolved",),
        to_status="closed",
        at=at,
        body="closed",
        action="patron.case_close",
        extra=extra,
    )


def reopen_case(
    conn: sqlite3.Connection, actor: str, case_id: int, *, at: str, reason: str
) -> dict[str, Any]:
    """Reopen a resolved/closed case inside the thirty-day window."""
    with mutate(conn):
        case = _case_view(conn, case_id)
        if case["status"] not in ("resolved", "closed"):
            raise StateError(
                f"case {case['reference']} is {case['status']}; only resolved"
                " or closed cases reopen",
                code="bad_transition",
            )
        moment = _moment(at)
        resolved = parse_datetime(case["resolved_at"], "resolved_at")
        if moment < resolved:
            raise ValidationError("reopening cannot predate the resolution", code="bad_time")
        if moment > resolved + timedelta(days=REOPEN_WINDOW_DAYS):
            raise StateError(
                f"case {case['reference']} was resolved more than"
                f" {REOPEN_WINDOW_DAYS} days ago; open a new case instead",
                code="reopen_window_passed",
            )
        first_due, resolution_due = _dues(moment, case["severity"])
        note = clean_text(reason, "reason", max_length=500)
        conn.execute(
            "UPDATE patron_cases SET status = 'in_progress', resolved_at = NULL,"
            " closed_at = NULL, satisfaction_score = NULL, resolution_summary = '',"
            " compensation_kind = 'none', compensation_cents = 0,"
            " first_response_due = ?, resolution_due = ?,"
            " reopened_count = reopened_count + 1 WHERE id = ?",
            (first_due, resolution_due, case_id),
        )
        _event(conn, case_id, "status", f"reopened: {note}", moment, actor)
        audit.record(conn, actor, "patron.case_reopen", "patron_case", case_id, {})
    return _case_view(conn, case_id)


def sweep_breaches(conn: sqlite3.Connection, actor: str, *, now: str) -> dict[str, Any]:
    """Escalate every open case that has breached an SLA clock.

    A case breaches when it has no first response past its first
    deadline, or is unresolved past its resolution deadline. Each
    sweep escalates a breached case at most once, and a case already
    escalated at or after the breached deadline is left alone, so
    re-running the sweep is safe.
    """
    moment = _moment(now, "now")
    stamp = format_datetime(moment)
    rows = conn.execute(
        """
        SELECT id, reference, severity, first_responded_at,
               first_response_due, resolution_due, escalated_at
          FROM patron_cases
         WHERE status IN ('open', 'acknowledged', 'in_progress')
           AND ((first_responded_at IS NULL AND first_response_due < ?)
                OR resolution_due < ?)
         ORDER BY resolution_due, id
        """,
        (stamp, stamp),
    ).fetchall()
    escalated: list[str] = []
    already_critical: list[str] = []
    for row in rows:
        breached_due = (
            row["first_response_due"]
            if row["first_responded_at"] is None and row["first_response_due"] < stamp
            else row["resolution_due"]
        )
        if row["escalated_at"] is not None and row["escalated_at"] >= breached_due:
            continue
        if row["severity"] == "critical":
            already_critical.append(str(row["reference"]))
            continue
        escalate_case(conn, actor, int(row["id"]), at=stamp, reason="SLA breach sweep")
        escalated.append(str(row["reference"]))
    return {
        "as_of": stamp,
        "breached": len(rows),
        "escalated": escalated,
        "already_critical": already_critical,
    }


# ----------------------------------------------------------------- reports


def _percent(part: int, whole: int) -> float | None:
    if whole == 0:
        return None
    return round(100.0 * part / whole, 1)


def summary_report(conn: sqlite3.Connection, *, since: str, until: str) -> dict[str, Any]:
    """SLA compliance, compensation and satisfaction for a period."""
    start = format_datetime(_moment(since, "since"))
    end = format_datetime(_moment(until, "until"))
    if end < start:
        raise ValidationError("until must not precede since", code="bad_range")
    rows = conn.execute(
        "SELECT * FROM patron_cases WHERE opened_at >= ? AND opened_at <= ?",
        (start, end),
    ).fetchall()
    cases = [dict(row) for row in rows]
    responded = [c for c in cases if c["first_responded_at"] is not None]
    resolved = [c for c in cases if c["resolved_at"] is not None]
    scored = [c for c in cases if c["satisfaction_score"] is not None]
    resolution_hours = [
        (
            parse_datetime(c["resolved_at"], "resolved_at")
            - parse_datetime(c["opened_at"], "opened_at")
        ).total_seconds()
        / 3600.0
        for c in resolved
    ]

    def split(key: str) -> dict[str, int]:
        counts: dict[str, int] = {}
        for case in cases:
            counts[str(case[key])] = counts.get(str(case[key]), 0) + 1
        return dict(sorted(counts.items()))

    return {
        "since": start,
        "until": end,
        "cases": len(cases),
        "by_kind": split("kind"),
        "by_category": split("category"),
        "by_severity": split("severity"),
        "by_status": split("status"),
        "first_response_met_pct": _percent(
            sum(1 for c in responded if c["first_responded_at"] <= c["first_response_due"]),
            len(responded),
        ),
        "resolution_met_pct": _percent(
            sum(1 for c in resolved if c["resolved_at"] <= c["resolution_due"]),
            len(resolved),
        ),
        "avg_resolution_hours": (
            round(sum(resolution_hours) / len(resolution_hours), 1) if resolution_hours else None
        ),
        "compensation_cents": sum(int(c["compensation_cents"]) for c in cases),
        "reopened": sum(int(c["reopened_count"]) for c in cases),
        "avg_satisfaction": (
            round(sum(int(c["satisfaction_score"]) for c in scored) / len(scored), 2)
            if scored
            else None
        ),
    }


def ageing_report(conn: sqlite3.Connection, *, now: str) -> dict[str, Any]:
    """The open queue bucketed by age, with breaches called out."""
    moment = _moment(now, "now")
    stamp = format_datetime(moment)
    rows = conn.execute(
        "SELECT * FROM patron_cases"
        " WHERE status IN ('open', 'acknowledged', 'in_progress') ORDER BY opened_at"
    ).fetchall()
    buckets = {"under_1d": 0, "1_to_3d": 0, "3_to_7d": 0, "over_7d": 0}
    breached_first: list[str] = []
    breached_resolution: list[str] = []
    unassigned = 0
    for row in rows:
        opened = parse_datetime(str(row["opened_at"]), "opened_at")
        age_days = (moment - opened).total_seconds() / 86400.0
        if age_days < 1:
            buckets["under_1d"] += 1
        elif age_days < 3:
            buckets["1_to_3d"] += 1
        elif age_days < 7:
            buckets["3_to_7d"] += 1
        else:
            buckets["over_7d"] += 1
        if row["first_responded_at"] is None and str(row["first_response_due"]) < stamp:
            breached_first.append(str(row["reference"]))
        if str(row["resolution_due"]) < stamp:
            breached_resolution.append(str(row["reference"]))
        if row["assignee_person_id"] is None:
            unassigned += 1
    return {
        "as_of": stamp,
        "open_cases": len(rows),
        "buckets": buckets,
        "unassigned": unassigned,
        "breached_first_response": breached_first,
        "breached_resolution": breached_resolution,
    }


def workload_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Open and resolved case counts per assignee, busiest first."""
    rows = conn.execute(
        """
        SELECT pe.code AS assignee_code, pe.name AS assignee_name,
               SUM(pc.status IN ('open', 'acknowledged', 'in_progress'))
                   AS open_cases,
               SUM(pc.status IN ('resolved', 'closed')) AS finished_cases,
               SUM(pc.severity IN ('high', 'critical')
                   AND pc.status IN ('open', 'acknowledged', 'in_progress'))
                   AS urgent_open
          FROM patron_cases pc
          JOIN people pe ON pe.id = pc.assignee_person_id
         GROUP BY pe.id
         ORDER BY open_cases DESC, pe.code
        """
    ).fetchall()
    return rows_list(rows)


def production_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Cases tied to one production's performances, by kind/category."""
    code = production_code.strip().upper()
    production = conn.execute(
        "SELECT id, code, title FROM productions WHERE code = ?", (code,)
    ).fetchone()
    if production is None:
        raise NotFoundError(f"production {code} does not exist", code="production_not_found")
    rows = conn.execute(
        """
        SELECT pc.kind, pc.category, pc.status, pc.compensation_cents
          FROM patron_cases pc
          JOIN performances pf ON pf.id = pc.performance_id
         WHERE pf.production_id = ?
        """,
        (production["id"],),
    ).fetchall()
    by_kind: dict[str, int] = {}
    by_category: dict[str, int] = {}
    open_cases = 0
    compensation = 0
    for row in rows:
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + 1
        by_category[str(row["category"])] = by_category.get(str(row["category"]), 0) + 1
        if row["status"] in OPEN_STATUSES:
            open_cases += 1
        compensation += int(row["compensation_cents"])
    return {
        "production_code": production["code"],
        "title": production["title"],
        "cases": len(rows),
        "open_cases": open_cases,
        "by_kind": dict(sorted(by_kind.items())),
        "by_category": dict(sorted(by_category.items())),
        "compensation_cents": compensation,
    }
