"""Puppetry department: puppets, operators, controls, assignments.

A puppet is a performing asset with a build/repair lifecycle, a crew
that must be trained and certified to work it, controls (strings,
rods, triggers, mechanisms) that wear and break, and a diary of
performances, rehearsals, maintenance, damage and transport. This
module enforces the gates that keep a puppet off stage until it is
genuinely show-ready, and keeps the money exact in integer cents.

Rules are enforced, not merely recorded:

* a **puppet** walks ``in_build -> ready -> in_repair -> ready`` with
  ``retired`` as a terminal exit from any status. The ready gate is
  the heart of the module: enough *certified* operators in lead and
  assistant roles to meet ``operators_required`` (a certified voice
  never counts toward the hands a puppet needs, and one person
  holding two certified roles still counts once), at least one
  certified lead, no broken controls, no open major or critical
  damage, and an inspection still inside its interval on the date
  judged -- a puppet that has never been inspected is not ready.
  A retired puppet takes no new assignments, rehearsals,
  maintenance or transport;
* **operators** are active people in lead/assistant/voice roles.
  Certification requires a training date, and the lead operator named
  on an assignment must be a certified lead operator of that puppet;
* **controls** walk ``ok -> worn -> broken -> replaced`` (any status
  may be recorded as the workshop finds it). A broken control blocks
  both the ready gate and assignment confirmation; replacing it
  unblocks. Worn is a warning only;
* an **assignment** binds a puppet to one performance. Planning is
  allowed while the puppet is still in build or in repair, but
  confirming requires the puppet ready, a certified lead named, no
  broken controls, no open major/critical damage, an inspection
  current on the performance date, and no live transport overlapping
  the performance window. The window is ``starts_at`` plus the
  production's ``runtime_minutes`` (120 minutes when the production
  advertises none). Neither the puppet nor its lead operator may be
  double-booked across overlapping live (planned/confirmed)
  assignments. A performed assignment is marked only from confirmed;
* **maintenance** (repair, cleaning, stringing, repaint, inspection,
  mechanism) walks ``scheduled -> in_progress -> done`` with a
  cancelled branch. Starting a repair on a ready puppet moves it to
  ``in_repair``. Completing an inspection stamps
  ``last_inspected_on``. Completing a repair returns an in-repair
  puppet to ``in_build`` -- never straight to ready -- once no other
  major/critical damage is open and no other repair is still in
  progress; it must pass the ready gate again like any build.
  Completed costs accumulate per puppet and per kind in exact cents;
  scheduled costs are estimates and never count as spend;
* **damage** is reported minor/major/critical. Critical damage moves
  a ready or in-build puppet to ``in_repair`` at once; major and
  critical damage block the ready gate and confirmation, while
  confirmed assignments already on the books are flagged in the
  digest rather than silently cancelled. Repairing major or critical
  damage requires a recorded repair cost (minor damage may honestly
  cost nothing); writing a puppet off retires it;
* a **rehearsal** books a puppet and a room for a window: neither may
  be double-booked against another live puppet rehearsal, and
  attendees must be operators of the puppet (any role) or its
  builder -- nobody else is in the room;
* **transport** moves a puppet between locations, in a crate for
  giant and marionette kinds. A puppet cannot be in two overlapping
  live transports, and cannot depart while a confirmed assignment
  falls inside the transit window. Arriving damaged after leaving
  good or worn auto-creates an open major damage report in the
  actor's name and moves the puppet to ``in_repair``.

Reports cover readiness for one performance (blockers and warnings
per assigned puppet), inspection due/overdue state, and a digest of
fleet value, repair spend, open damage, overdue inspections,
upcoming transport, unconfirmed assignments and confirmed
assignments put at risk by later damage or breakage.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate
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

PUPPET_KINDS = (
    "rod",
    "hand",
    "marionette",
    "shadow",
    "bunraku",
    "tabletop",
    "giant",
    "other",
)
PUPPET_STATUSES = ("in_build", "ready", "in_repair", "retired")
OPERATOR_ROLES = ("lead", "assistant", "voice")
HANDS_ROLES = ("lead", "assistant")
CONTROL_KINDS = ("string", "rod", "trigger", "cable", "mouth", "eye", "other")
CONTROL_STATUSES = ("ok", "worn", "broken", "replaced")
ASSIGNMENT_STATUSES = ("planned", "confirmed", "cancelled", "performed")
LIVE_ASSIGNMENT_STATUSES = ("planned", "confirmed")
MAINTENANCE_KINDS = (
    "repair",
    "cleaning",
    "stringing",
    "repaint",
    "inspection",
    "mechanism",
)
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
REHEARSAL_FOCUSES = ("manipulation", "voice", "sync", "fight", "dance", "other")
REHEARSAL_STATUSES = ("scheduled", "completed", "cancelled")
DAMAGE_SEVERITIES = ("minor", "major", "critical")
DAMAGE_STATUSES = ("open", "in_repair", "repaired", "written_off")
OPEN_DAMAGE_STATUSES = ("open", "in_repair")
TRANSPORT_CONDITIONS = ("good", "worn", "damaged")
TRANSPORT_STATUSES = ("planned", "in_transit", "arrived", "cancelled")
LIVE_TRANSPORT_STATUSES = ("planned", "in_transit")
CRATE_REQUIRED_KINDS = ("giant", "marionette")
DEFAULT_RUNTIME_MINUTES = 120
INSPECTION_DUE_WINDOW_DAYS = 14
MAX_VALUE_CENTS = 100_000_000


# ----------------------------------------------------------------- fetchers


def _puppet_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pr.code AS production_code, b.code AS builder_code,"
        " b.name AS builder_name FROM puppets p"
        " LEFT JOIN productions pr ON pr.id = p.production_id"
        " LEFT JOIN people b ON b.id = p.builder_person_id WHERE p.code = ?",
        (clean_code(code, "puppet code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"puppet {code} not found", code="puppet_not_found")
    return dict(row)


def _puppet_by_id(conn: sqlite3.Connection, puppet_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT code FROM puppets WHERE id = ?", (puppet_id,)).fetchone()
    if row is None:
        raise NotFoundError(f"puppet #{puppet_id} not found", code="puppet_not_found")
    return _puppet_record(conn, str(row["code"]))


def _assignment_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS puppet_code, p.name AS puppet_name,"
        " p.status AS puppet_status, pf.starts_at,"
        " pf.starts_at AS performance_starts_at,"
        " pf.status AS performance_status, pf.production_id,"
        " pr.code AS production_code, pr.runtime_minutes,"
        " lead.code AS lead_operator_code, lead.name AS lead_operator_name"
        " FROM puppet_assignments a JOIN puppets p ON p.id = a.puppet_id"
        " JOIN performances pf ON pf.id = a.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " LEFT JOIN people lead ON lead.id = a.lead_operator_person_id"
        " WHERE a.code = ?",
        (clean_code(code, "assignment code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"puppet assignment {code} not found", code="puppet_assignment_not_found"
        )
    return dict(row)


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, p.code AS puppet_code, t.code AS technician_code,"
        " t.name AS technician_name FROM puppet_maintenance m"
        " JOIN puppets p ON p.id = m.puppet_id"
        " LEFT JOIN people t ON t.id = m.technician_person_id WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"puppet maintenance {code} not found", code="puppet_maintenance_not_found"
        )
    return dict(row)


def _rehearsal_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, p.code AS puppet_code FROM puppet_rehearsals r"
        " JOIN puppets p ON p.id = r.puppet_id WHERE r.code = ?",
        (clean_code(code, "rehearsal code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"puppet rehearsal {code} not found", code="puppet_rehearsal_not_found")
    return dict(row)


def _damage_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, p.code AS puppet_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM puppet_damage d"
        " JOIN puppets p ON p.id = d.puppet_id"
        " LEFT JOIN performances pf ON pf.id = d.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE d.code = ?",
        (clean_code(code, "damage code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"puppet damage {code} not found", code="puppet_damage_not_found")
    return dict(row)


def _transport_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, p.code AS puppet_code, p.kind AS puppet_kind"
        " FROM puppet_transport t JOIN puppets p ON p.id = t.puppet_id"
        " WHERE t.code = ?",
        (clean_code(code, "transport code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"puppet transport {code} not found", code="puppet_transport_not_found")
    return dict(row)


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code, pr.runtime_minutes"
        " FROM performances pf JOIN productions pr ON pr.id = pf.production_id"
        " WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    return dict(row)


def _active_person(conn: sqlite3.Connection, code: str, role: str) -> dict[str, Any]:
    person = people.get_person(conn, code)
    if person["status"] != "active":
        raise StateError(f"{role} {person['code']} is inactive", code="person_inactive")
    return dict(person)


def _refuse_retired(puppet: dict[str, Any], what: str) -> None:
    if puppet["status"] == "retired":
        raise StateError(
            f"puppet {puppet['code']} is retired; no new {what}", code="puppet_retired"
        )


def _performance_window(performance: dict[str, Any]) -> tuple[datetime, datetime]:
    """Curtain window: starts_at plus runtime (120 when unadvertised)."""
    starts = parse_datetime(str(performance["starts_at"]))
    runtime = int(performance["runtime_minutes"]) or DEFAULT_RUNTIME_MINUTES
    return starts, starts + timedelta(minutes=runtime)


def _overlaps(
    first_start: datetime,
    first_end: datetime,
    second_start: datetime,
    second_end: datetime,
) -> bool:
    return first_start < second_end and second_start < first_end


# ------------------------------------------------------------ ready gate


def _certified_hands(conn: sqlite3.Connection, puppet_id: int) -> tuple[int, int]:
    """(distinct certified lead/assistant people, certified leads)."""
    row = conn.execute(
        "SELECT COUNT(DISTINCT person_id) AS hands,"
        " COUNT(DISTINCT CASE WHEN role = 'lead' THEN person_id END) AS leads"
        " FROM puppet_operators WHERE puppet_id = ? AND certified = 1"
        " AND role IN ('lead', 'assistant')",
        (puppet_id,),
    ).fetchone()
    return int(row["hands"]), int(row["leads"])


def _controls_by_status(conn: sqlite3.Connection, puppet_id: int, status: str) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM puppet_controls WHERE puppet_id = ? AND status = ?" " ORDER BY name",
        (puppet_id, status),
    ).fetchall()
    return [str(row["name"]) for row in rows]


def _open_damage(
    conn: sqlite3.Connection, puppet_id: int, severities: tuple[str, ...]
) -> list[dict[str, Any]]:
    marks = ", ".join("?" for _ in severities)
    rows = conn.execute(
        f"SELECT code, severity, status FROM puppet_damage WHERE puppet_id = ?"
        f" AND status IN ('open', 'in_repair') AND severity IN ({marks})"
        " ORDER BY code",
        (puppet_id, *severities),
    ).fetchall()
    return [dict(row) for row in rows]


def inspection_due_on(puppet: dict[str, Any]) -> date | None:
    """Date the current inspection runs out, or None if never inspected."""
    if puppet["last_inspected_on"] is None:
        return None
    inspected: date = parse_date(str(puppet["last_inspected_on"]), "last_inspected_on")
    due: date = inspected + timedelta(days=int(puppet["inspection_interval_days"]))
    return due


def ready_blockers(
    conn: sqlite3.Connection, puppet: dict[str, Any], as_of: date
) -> list[dict[str, str]]:
    """Every reason a puppet may not be marked ready on ``as_of``.

    Each blocker is ``{"code": ..., "message": ...}`` so reports and
    the CLI can name the same reasons the gate enforces.
    """
    blockers: list[dict[str, str]] = []
    hands, leads = _certified_hands(conn, int(puppet["id"]))
    required = int(puppet["operators_required"])
    if hands < required:
        blockers.append(
            {
                "code": "operators_short",
                "message": (
                    f"{hands} certified lead/assistant operator(s)," f" {required} required"
                ),
            }
        )
    if leads < 1:
        blockers.append({"code": "no_certified_lead", "message": "no certified lead operator"})
    broken = _controls_by_status(conn, int(puppet["id"]), "broken")
    if broken:
        blockers.append(
            {
                "code": "broken_controls",
                "message": f"broken control(s): {', '.join(broken)}",
            }
        )
    damage = _open_damage(conn, int(puppet["id"]), ("major", "critical"))
    if damage:
        named = ", ".join(f"{row['code']} ({row['severity']})" for row in damage)
        blockers.append({"code": "open_damage", "message": f"open major/critical damage: {named}"})
    due = inspection_due_on(puppet)
    if due is None:
        blockers.append({"code": "never_inspected", "message": "never inspected"})
    elif as_of > due:
        blockers.append(
            {
                "code": "inspection_overdue",
                "message": (
                    f"inspection ran out {due.isoformat()}"
                    f" ({(as_of - due).days} day(s) before {as_of.isoformat()})"
                ),
            }
        )
    return blockers


def _enforce_ready_gate(conn: sqlite3.Connection, puppet: dict[str, Any], as_of: date) -> None:
    blockers = ready_blockers(conn, puppet, as_of)
    if blockers:
        reasons = "; ".join(blocker["message"] for blocker in blockers)
        raise StateError(
            f"puppet {puppet['code']} is not ready: {reasons}",
            code="puppet_not_ready",
        )


# ------------------------------------------------------------------ puppets


def add_puppet(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    production_code: str | None = None,
    builder_code: str | None = None,
    operators_required: int = 1,
    weight_grams: int = 0,
    value_cents: int = 0,
    inspection_interval_days: int = 90,
    last_inspected_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Register one puppet in build, optionally for a production."""
    actor = require_actor(actor)
    puppet_code = clean_code(code, "puppet code")
    choice(kind, PUPPET_KINDS, "kind")
    bounded_int(operators_required, "operators_required", minimum=1, maximum=10)
    bounded_int(weight_grams, "weight_grams", minimum=0, maximum=10_000_000)
    bounded_cents(value_cents, "value_cents", maximum=MAX_VALUE_CENTS)
    bounded_int(inspection_interval_days, "inspection_interval_days", minimum=1, maximum=730)
    inspected = (
        parse_date(last_inspected_on, "last_inspected_on")
        if last_inspected_on is not None
        else None
    )
    production_id: int | None = None
    production_label: str | None = None
    if production_code is not None:
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        production_id = int(production["id"])
        production_label = str(production["code"])
    builder_id: int | None = None
    if builder_code is not None:
        builder_id = int(_active_person(conn, builder_code, "builder")["id"])
    with mutate(conn):
        if conn.execute("SELECT id FROM puppets WHERE code = ?", (puppet_code,)).fetchone():
            raise ConflictError(f"puppet {puppet_code} already exists", code="puppet_exists")
        cursor = conn.execute(
            "INSERT INTO puppets (code, name, kind, production_id,"
            " builder_person_id, operators_required, weight_grams,"
            " value_cents, inspection_interval_days, last_inspected_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                puppet_code,
                clean_text(name, "name"),
                kind,
                production_id,
                builder_id,
                operators_required,
                weight_grams,
                value_cents,
                inspection_interval_days,
                inspected.isoformat() if inspected is not None else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.puppet_add",
            "puppet",
            int(cursor.lastrowid or 0),
            {"code": puppet_code, "kind": kind, "production": production_label},
        )
    return get_puppet(conn, puppet_code)


def _maintenance_totals(conn: sqlite3.Connection, puppet_id: int) -> tuple[int, dict[str, int]]:
    """Completed maintenance spend, total and per kind, exact cents."""
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    rows = conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM puppet_maintenance WHERE puppet_id = ? AND status = 'done'"
        " GROUP BY kind",
        (puppet_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def get_puppet(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One puppet with operators, controls, costs and gate counts."""
    puppet = _puppet_record(conn, code)
    puppet["operators"] = list_operators(conn, puppet_code=str(puppet["code"]))
    puppet["controls"] = list_controls(conn, puppet_code=str(puppet["code"]))
    hands, leads = _certified_hands(conn, int(puppet["id"]))
    puppet["certified_operators"] = hands
    puppet["certified_leads"] = leads
    puppet["broken_controls"] = _controls_by_status(conn, int(puppet["id"]), "broken")
    puppet["worn_controls"] = _controls_by_status(conn, int(puppet["id"]), "worn")
    total, by_kind = _maintenance_totals(conn, int(puppet["id"]))
    puppet["maintenance_cost_cents"] = total
    puppet["maintenance_by_kind_cents"] = by_kind
    damage = _open_damage(conn, int(puppet["id"]), DAMAGE_SEVERITIES)
    puppet["open_damage"] = damage
    puppet["open_damage_count"] = len(damage)
    due = inspection_due_on(puppet)
    puppet["inspection_due_on"] = due.isoformat() if due is not None else None
    return puppet


def list_puppets(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Puppets by code, optionally filtered."""
    if kind is not None:
        choice(kind, PUPPET_KINDS, "kind")
    if status is not None:
        choice(status, PUPPET_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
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
    rows = conn.execute(f"SELECT code FROM puppets {where} ORDER BY code", params).fetchall()
    return [get_puppet(conn, str(row["code"])) for row in rows]


def mark_ready(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Mark an in-build or in-repair puppet ready, gate enforced.

    The gate is judged on ``as_of``: certified hands, a certified
    lead, no broken controls, no open major/critical damage, and an
    inspection inside its interval.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    puppet = _puppet_record(conn, code)
    if puppet["status"] == "ready":
        raise StateError(f"puppet {puppet['code']} is already ready", code="no_change")
    _refuse_retired(puppet, "ready marking")
    with mutate(conn):
        _enforce_ready_gate(conn, puppet, day)
        conn.execute("UPDATE puppets SET status = 'ready' WHERE id = ?", (puppet["id"],))
        audit.record(
            conn,
            actor,
            "puppetry.puppet_ready",
            "puppet",
            int(puppet["id"]),
            {
                "code": puppet["code"],
                "from": puppet["status"],
                "as_of": day.isoformat(),
            },
        )
    return get_puppet(conn, code)


def mark_repair(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a ready or in-build puppet to the workshop."""
    actor = require_actor(actor)
    puppet = _puppet_record(conn, code)
    if puppet["status"] == "in_repair":
        raise StateError(f"puppet {puppet['code']} is already in repair", code="no_change")
    _refuse_retired(puppet, "repair")
    with mutate(conn):
        conn.execute("UPDATE puppets SET status = 'in_repair' WHERE id = ?", (puppet["id"],))
        audit.record(
            conn,
            actor,
            "puppetry.puppet_repair",
            "puppet",
            int(puppet["id"]),
            {"code": puppet["code"], "from": puppet["status"]},
        )
    return get_puppet(conn, code)


def retire_puppet(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a puppet from any status; retirement is terminal.

    Live assignments are not silently cancelled: they stay on the
    books and surface as readiness blockers and digest risks until
    the department cancels or reassigns them.
    """
    actor = require_actor(actor)
    puppet = _puppet_record(conn, code)
    if puppet["status"] == "retired":
        raise StateError(f"puppet {puppet['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute("UPDATE puppets SET status = 'retired' WHERE id = ?", (puppet["id"],))
        audit.record(
            conn,
            actor,
            "puppetry.puppet_retire",
            "puppet",
            int(puppet["id"]),
            {"code": puppet["code"], "from": puppet["status"]},
        )
    return get_puppet(conn, code)


# ---------------------------------------------------------------- operators


def _operator_view(row: sqlite3.Row) -> dict[str, Any]:
    view = dict(row)
    view["certified"] = bool(view["certified"])
    return view


def add_operator(
    conn: sqlite3.Connection,
    actor: str,
    *,
    puppet_code: str,
    person_code: str,
    role: str = "lead",
    trained_on: str | None = None,
    certified: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Attach an active person to a puppet in one operator role."""
    actor = require_actor(actor)
    choice(role, OPERATOR_ROLES, "role")
    trained = parse_date(trained_on, "trained_on") if trained_on is not None else None
    if certified and trained is None:
        raise ValidationError(
            "certification requires a trained_on date", code="certification_untrained"
        )
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "operators")
    person = _active_person(conn, person_code, "operator")
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM puppet_operators WHERE puppet_id = ?" " AND person_id = ? AND role = ?",
            (puppet["id"], person["id"], role),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} is already a {role} operator of {puppet['code']}",
                code="puppet_operator_exists",
            )
        cursor = conn.execute(
            "INSERT INTO puppet_operators (puppet_id, person_id, role,"
            " trained_on, certified, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                puppet["id"],
                person["id"],
                role,
                trained.isoformat() if trained is not None else None,
                int(certified),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.operator_add",
            "puppet_operator",
            int(cursor.lastrowid or 0),
            {
                "puppet": puppet["code"],
                "person": person["code"],
                "role": role,
                "certified": certified,
            },
        )
    return get_operator(conn, str(puppet["code"]), str(person["code"]), role)


def get_operator(
    conn: sqlite3.Connection, puppet_code: str, person_code: str, role: str
) -> dict[str, Any]:
    """One operator row with puppet and person resolved."""
    choice(role, OPERATOR_ROLES, "role")
    puppet = _puppet_record(conn, puppet_code)
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT o.*, p.code AS puppet_code, pe.code AS person_code,"
        " pe.name AS person_name, pe.status AS person_status"
        " FROM puppet_operators o JOIN puppets p ON p.id = o.puppet_id"
        " JOIN people pe ON pe.id = o.person_id"
        " WHERE o.puppet_id = ? AND o.person_id = ? AND o.role = ?",
        (puppet["id"], person["id"], role),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} is not a {role} operator of {puppet['code']}",
            code="puppet_operator_not_found",
        )
    return _operator_view(row)


def list_operators(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    person_code: str | None = None,
    role: str | None = None,
    certified: bool | None = None,
) -> list[dict[str, Any]]:
    """Operators by puppet, role and person, optionally filtered."""
    if role is not None:
        choice(role, OPERATOR_ROLES, "role")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("o.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if person_code is not None:
        clauses.append("o.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if role is not None:
        clauses.append("o.role = ?")
        params.append(role)
    if certified is not None:
        clauses.append("o.certified = ?")
        params.append(int(certified))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT o.*, p.code AS puppet_code, pe.code AS person_code,"
        " pe.name AS person_name, pe.status AS person_status"
        " FROM puppet_operators o JOIN puppets p ON p.id = o.puppet_id"
        f" JOIN people pe ON pe.id = o.person_id {where}"
        " ORDER BY p.code, o.role, pe.code",
        params,
    ).fetchall()
    return [_operator_view(row) for row in rows]


def certify_operator(
    conn: sqlite3.Connection,
    actor: str,
    puppet_code: str,
    person_code: str,
    role: str,
    *,
    trained_on: str | None = None,
) -> dict[str, Any]:
    """Certify one operator; a training date must be on record."""
    actor = require_actor(actor)
    trained = parse_date(trained_on, "trained_on") if trained_on is not None else None
    operator = get_operator(conn, puppet_code, person_code, role)
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "operator certification")
    person = _active_person(conn, person_code, "operator")
    if operator["certified"]:
        raise StateError(
            f"{person['code']} is already a certified {role} on {puppet['code']}",
            code="no_change",
        )
    effective = trained.isoformat() if trained is not None else operator["trained_on"]
    if effective is None:
        raise ValidationError(
            "certification requires a trained_on date", code="certification_untrained"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_operators SET certified = 1, trained_on = ? WHERE id = ?",
            (effective, operator["id"]),
        )
        audit.record(
            conn,
            actor,
            "puppetry.operator_certify",
            "puppet_operator",
            int(operator["id"]),
            {"puppet": puppet["code"], "person": person["code"], "role": role},
        )
    return get_operator(conn, puppet_code, person_code, role)


def _certified_lead(conn: sqlite3.Connection, puppet_id: int, person_id: int) -> bool:
    row = conn.execute(
        "SELECT id FROM puppet_operators WHERE puppet_id = ? AND person_id = ?"
        " AND role = 'lead' AND certified = 1",
        (puppet_id, person_id),
    ).fetchone()
    return row is not None


# ----------------------------------------------------------------- controls


def add_control(
    conn: sqlite3.Connection,
    actor: str,
    *,
    puppet_code: str,
    name: str,
    kind: str,
    status: str = "ok",
    notes: str = "",
) -> dict[str, Any]:
    """Register one control (string, rod, trigger...) on a puppet."""
    actor = require_actor(actor)
    choice(kind, CONTROL_KINDS, "kind")
    choice(status, CONTROL_STATUSES, "status")
    clean_name = clean_text(name, "name", max_length=120)
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "controls")
    with mutate(conn):
        clash = conn.execute(
            "SELECT name FROM puppet_controls WHERE puppet_id = ?" " AND lower(name) = lower(?)",
            (puppet["id"], clean_name),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"puppet {puppet['code']} already has a control {clash['name']}",
                code="puppet_control_exists",
            )
        cursor = conn.execute(
            "INSERT INTO puppet_controls (puppet_id, name, kind, status, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                puppet["id"],
                clean_name,
                kind,
                status,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.control_add",
            "puppet_control",
            int(cursor.lastrowid or 0),
            {"puppet": puppet["code"], "name": clean_name, "kind": kind},
        )
    return get_control(conn, str(puppet["code"]), clean_name)


def get_control(conn: sqlite3.Connection, puppet_code: str, name: str) -> dict[str, Any]:
    """One control with its puppet resolved (name case-insensitive)."""
    puppet = _puppet_record(conn, puppet_code)
    row = conn.execute(
        "SELECT c.*, p.code AS puppet_code FROM puppet_controls c"
        " JOIN puppets p ON p.id = c.puppet_id"
        " WHERE c.puppet_id = ? AND lower(c.name) = lower(?)",
        (puppet["id"], clean_text(name, "name", max_length=120)),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"puppet {puppet['code']} has no control {name}",
            code="puppet_control_not_found",
        )
    return dict(row)


def list_controls(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Controls by puppet and name, optionally filtered."""
    if status is not None:
        choice(status, CONTROL_STATUSES, "status")
    if kind is not None:
        choice(kind, CONTROL_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("c.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("c.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.*, p.code AS puppet_code FROM puppet_controls c"
        f" JOIN puppets p ON p.id = c.puppet_id {where}"
        " ORDER BY p.code, c.name",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def set_control_status(
    conn: sqlite3.Connection, actor: str, puppet_code: str, name: str, status: str
) -> dict[str, Any]:
    """Record a control ok/worn/broken/replaced as the workshop finds it.

    Breaking a control on a ready puppet does not silently unready
    it, but it blocks assignment confirmation and readiness until
    the control is replaced.
    """
    actor = require_actor(actor)
    choice(status, CONTROL_STATUSES, "status")
    control = get_control(conn, puppet_code, name)
    if control["status"] == status:
        raise StateError(f"control {control['name']} is already {status}", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_controls SET status = ? WHERE id = ?",
            (status, control["id"]),
        )
        audit.record(
            conn,
            actor,
            "puppetry.control_status",
            "puppet_control",
            int(control["id"]),
            {
                "puppet": control["puppet_code"],
                "name": control["name"],
                "from": control["status"],
                "to": status,
            },
        )
    return get_control(conn, puppet_code, name)


# -------------------------------------------------------------- assignments


def _live_assignment_windows(
    conn: sqlite3.Connection,
    *,
    puppet_id: int | None = None,
    lead_person_id: int | None = None,
    exclude_assignment_id: int | None = None,
) -> list[dict[str, Any]]:
    clauses = ["a.status IN ('planned', 'confirmed')"]
    params: list[Any] = []
    if puppet_id is not None:
        clauses.append("a.puppet_id = ?")
        params.append(puppet_id)
    if lead_person_id is not None:
        clauses.append("a.lead_operator_person_id = ?")
        params.append(lead_person_id)
    if exclude_assignment_id is not None:
        clauses.append("a.id <> ?")
        params.append(exclude_assignment_id)
    rows = conn.execute(
        "SELECT a.*, p.code AS puppet_code, pf.starts_at, pr.runtime_minutes,"
        " lead.code AS lead_operator_code FROM puppet_assignments a"
        " JOIN puppets p ON p.id = a.puppet_id"
        " JOIN performances pf ON pf.id = a.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " LEFT JOIN people lead ON lead.id = a.lead_operator_person_id"
        f" WHERE {' AND '.join(clauses)} ORDER BY pf.starts_at, a.code",
        params,
    ).fetchall()
    windows = []
    for row in rows:
        entry = dict(row)
        starts, ends = _performance_window(entry)
        entry["window_starts_at"] = format_datetime(starts)
        entry["window_ends_at"] = format_datetime(ends)
        windows.append(entry)
    return windows


def _check_assignment_conflicts(
    conn: sqlite3.Connection,
    *,
    puppet: dict[str, Any],
    lead_person_id: int | None,
    starts: datetime,
    ends: datetime,
    exclude_assignment_id: int | None = None,
) -> None:
    for other in _live_assignment_windows(
        conn, puppet_id=int(puppet["id"]), exclude_assignment_id=exclude_assignment_id
    ):
        other_start = parse_datetime(str(other["window_starts_at"]))
        other_end = parse_datetime(str(other["window_ends_at"]))
        if _overlaps(starts, ends, other_start, other_end):
            raise ConflictError(
                f"puppet {puppet['code']} is already assigned in {other['code']}"
                f" ({other['window_starts_at']} to {other['window_ends_at']})",
                code="puppet_double_booked",
            )
    if lead_person_id is None:
        return
    for other in _live_assignment_windows(
        conn,
        lead_person_id=lead_person_id,
        exclude_assignment_id=exclude_assignment_id,
    ):
        other_start = parse_datetime(str(other["window_starts_at"]))
        other_end = parse_datetime(str(other["window_ends_at"]))
        if _overlaps(starts, ends, other_start, other_end):
            raise ConflictError(
                f"lead operator {other['lead_operator_code']} already leads"
                f" {other['puppet_code']} in assignment {other['code']}"
                f" ({other['window_starts_at']} to {other['window_ends_at']})",
                code="lead_operator_double_booked",
            )


def _validate_lead(
    conn: sqlite3.Connection, puppet: dict[str, Any], lead_code: str
) -> dict[str, Any]:
    lead = _active_person(conn, lead_code, "lead operator")
    if not _certified_lead(conn, int(puppet["id"]), int(lead["id"])):
        raise StateError(
            f"{lead['code']} is not a certified lead operator of {puppet['code']}",
            code="lead_not_certified",
        )
    return lead


def add_assignment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    puppet_code: str,
    performance_id: int,
    lead_operator_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a puppet into one performance.

    Planning is allowed while the puppet is in build or in repair;
    only confirmation demands show-readiness. The puppet and its
    lead are refused double-booking across overlapping performance
    windows from the moment the plan exists.
    """
    actor = require_actor(actor)
    assignment_code = clean_code(code, "assignment code")
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "assignments")
    performance = _performance(conn, performance_id)
    if performance["status"] in ("cancelled", "performed"):
        raise StateError(
            f"performance #{performance_id} is {performance['status']}",
            code="performance_not_live",
        )
    lead_id: int | None = None
    lead_label: str | None = None
    if lead_operator_code is not None:
        lead = _validate_lead(conn, puppet, lead_operator_code)
        lead_id = int(lead["id"])
        lead_label = str(lead["code"])
    starts, ends = _performance_window(performance)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM puppet_assignments WHERE code = ?", (assignment_code,)
        ).fetchone():
            raise ConflictError(
                f"puppet assignment {assignment_code} already exists",
                code="puppet_assignment_exists",
            )
        _check_assignment_conflicts(
            conn, puppet=puppet, lead_person_id=lead_id, starts=starts, ends=ends
        )
        cursor = conn.execute(
            "INSERT INTO puppet_assignments (code, puppet_id, performance_id,"
            " lead_operator_person_id, notes) VALUES (?, ?, ?, ?, ?)",
            (
                assignment_code,
                puppet["id"],
                performance_id,
                lead_id,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.assignment_add",
            "puppet_assignment",
            int(cursor.lastrowid or 0),
            {
                "code": assignment_code,
                "puppet": puppet["code"],
                "performance_id": performance_id,
                "lead": lead_label,
            },
        )
    return get_assignment(conn, assignment_code)


def get_assignment(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One assignment with its performance window resolved."""
    assignment = _assignment_record(conn, code)
    starts, ends = _performance_window(assignment)
    assignment["window_starts_at"] = format_datetime(starts)
    assignment["window_ends_at"] = format_datetime(ends)
    return assignment


def list_assignments(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    performance_id: int | None = None,
    status: str | None = None,
    lead_operator_code: str | None = None,
) -> list[dict[str, Any]]:
    """Assignments in performance order, optionally filtered."""
    if status is not None:
        choice(status, ASSIGNMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("a.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if performance_id is not None:
        clauses.append("a.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("a.status = ?")
        params.append(status)
    if lead_operator_code is not None:
        clauses.append("a.lead_operator_person_id = ?")
        params.append(people.get_person(conn, lead_operator_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT a.code FROM puppet_assignments a"
        " JOIN performances pf ON pf.id = a.performance_id"
        f" {where} ORDER BY pf.starts_at, a.code",
        params,
    ).fetchall()
    return [get_assignment(conn, str(row["code"])) for row in rows]


def _transport_overlap(
    conn: sqlite3.Connection, puppet_id: int, starts: datetime, ends: datetime
) -> dict[str, Any] | None:
    rows = conn.execute(
        "SELECT * FROM puppet_transport WHERE puppet_id = ?"
        " AND status IN ('planned', 'in_transit') ORDER BY departs_at, code",
        (puppet_id,),
    ).fetchall()
    for row in rows:
        transport = dict(row)
        departs = parse_datetime(str(transport["departs_at"]))
        arrives = parse_datetime(str(transport["arrives_at"]))
        if _overlaps(starts, ends, departs, arrives):
            return transport
    return None


def confirm_assignment(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    lead_operator_code: str | None = None,
) -> dict[str, Any]:
    """Confirm a planned assignment; the puppet must be show-ready.

    A lead may be named (or replaced) at confirmation time. The
    puppet must be ``ready``, the lead a certified lead operator of
    it, no control broken, no major/critical damage open, the
    inspection current on the performance date, and no live
    transport overlapping the performance window.
    """
    actor = require_actor(actor)
    assignment = _assignment_record(conn, code)
    if assignment["status"] != "planned":
        raise StateError(
            f"assignment {assignment['code']} is {assignment['status']}" " and cannot be confirmed",
            code="bad_assignment_transition",
        )
    if assignment["performance_status"] in ("cancelled", "performed"):
        raise StateError(
            f"performance #{assignment['performance_id']} is"
            f" {assignment['performance_status']}",
            code="performance_not_live",
        )
    puppet = _puppet_by_id(conn, int(assignment["puppet_id"]))
    if puppet["status"] != "ready":
        raise StateError(
            f"puppet {puppet['code']} is {puppet['status']};" " only a ready puppet is confirmed",
            code="puppet_not_ready",
        )
    lead_id = assignment["lead_operator_person_id"]
    if lead_operator_code is not None:
        lead_id = int(_validate_lead(conn, puppet, lead_operator_code)["id"])
    if lead_id is None:
        raise StateError(
            f"assignment {assignment['code']} has no lead operator named",
            code="assignment_no_lead",
        )
    lead_row = conn.execute("SELECT code, status FROM people WHERE id = ?", (lead_id,)).fetchone()
    if lead_row is None or lead_row["status"] != "active":
        raise StateError("the named lead operator is inactive", code="person_inactive")
    if not _certified_lead(conn, int(puppet["id"]), int(lead_id)):
        raise StateError(
            f"{lead_row['code']} is not a certified lead operator" f" of {puppet['code']}",
            code="lead_not_certified",
        )
    broken = _controls_by_status(conn, int(puppet["id"]), "broken")
    if broken:
        raise StateError(
            f"puppet {puppet['code']} has broken control(s): {', '.join(broken)}",
            code="broken_controls",
        )
    damage = _open_damage(conn, int(puppet["id"]), ("major", "critical"))
    if damage:
        named = ", ".join(f"{row['code']} ({row['severity']})" for row in damage)
        raise StateError(
            f"puppet {puppet['code']} has open major/critical damage: {named}",
            code="open_damage",
        )
    starts, ends = _performance_window(assignment)
    due = inspection_due_on(puppet)
    if due is None or starts.date() > due:
        raise StateError(
            f"puppet {puppet['code']} inspection is not current on" f" {starts.date().isoformat()}",
            code="inspection_overdue",
        )
    transport = _transport_overlap(conn, int(puppet["id"]), starts, ends)
    if transport is not None:
        raise StateError(
            f"puppet {puppet['code']} is in transport {transport['code']}"
            f" ({transport['departs_at']} to {transport['arrives_at']})"
            " across this performance",
            code="puppet_in_transit",
        )
    with mutate(conn):
        _check_assignment_conflicts(
            conn,
            puppet=puppet,
            lead_person_id=int(lead_id),
            starts=starts,
            ends=ends,
            exclude_assignment_id=int(assignment["id"]),
        )
        conn.execute(
            "UPDATE puppet_assignments SET status = 'confirmed',"
            " lead_operator_person_id = ? WHERE id = ?",
            (lead_id, assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            "puppetry.assignment_confirm",
            "puppet_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "puppet": puppet["code"]},
        )
    return get_assignment(conn, code)


def cancel_assignment(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a planned or confirmed assignment."""
    actor = require_actor(actor)
    assignment = _assignment_record(conn, code)
    if assignment["status"] not in LIVE_ASSIGNMENT_STATUSES:
        raise StateError(
            f"assignment {assignment['code']} is {assignment['status']}" " and cannot be cancelled",
            code="bad_assignment_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_assignments SET status = 'cancelled' WHERE id = ?",
            (assignment["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.assignment_cancel",
            "puppet_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "from": assignment["status"]},
        )
    return get_assignment(conn, code)


def mark_assignment_performed(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Mark a confirmed assignment performed after the show."""
    actor = require_actor(actor)
    assignment = _assignment_record(conn, code)
    if assignment["status"] != "confirmed":
        raise StateError(
            f"assignment {assignment['code']} is {assignment['status']};"
            " only a confirmed assignment is marked performed",
            code="bad_assignment_transition",
        )
    if assignment["performance_status"] == "cancelled":
        raise StateError(
            f"performance #{assignment['performance_id']} was cancelled",
            code="performance_not_live",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_assignments SET status = 'performed' WHERE id = ?",
            (assignment["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.assignment_performed",
            "puppet_assignment",
            int(assignment["id"]),
            {"code": assignment["code"]},
        )
    return get_assignment(conn, code)


# -------------------------------------------------------------- maintenance


def add_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    puppet_code: str,
    kind: str,
    scheduled_on: str,
    technician_code: str | None = None,
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Schedule one maintenance job; the cost is an estimate until done."""
    actor = require_actor(actor)
    maintenance_code = clean_code(code, "maintenance code")
    choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "maintenance")
    technician_id: int | None = None
    if technician_code is not None:
        technician_id = int(_active_person(conn, technician_code, "technician")["id"])
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM puppet_maintenance WHERE code = ?", (maintenance_code,)
        ).fetchone():
            raise ConflictError(
                f"puppet maintenance {maintenance_code} already exists",
                code="puppet_maintenance_exists",
            )
        cursor = conn.execute(
            "INSERT INTO puppet_maintenance (code, puppet_id, kind,"
            " technician_person_id, scheduled_on, cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                maintenance_code,
                puppet["id"],
                kind,
                technician_id,
                scheduled.isoformat(),
                cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.maintenance_add",
            "puppet_maintenance",
            int(cursor.lastrowid or 0),
            {"code": maintenance_code, "puppet": puppet["code"], "kind": kind},
        )
    return get_maintenance(conn, maintenance_code)


def get_maintenance(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One maintenance job with puppet and technician resolved."""
    return _maintenance_record(conn, code)


def list_maintenance(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Maintenance in scheduled order, optionally filtered."""
    if status is not None:
        choice(status, MAINTENANCE_STATUSES, "status")
    if kind is not None:
        choice(kind, MAINTENANCE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("m.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if status is not None:
        clauses.append("m.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.code FROM puppet_maintenance m" f" {where} ORDER BY m.scheduled_on, m.code",
        params,
    ).fetchall()
    return [get_maintenance(conn, str(row["code"])) for row in rows]


def start_maintenance(
    conn: sqlite3.Connection, actor: str, code: str, *, started_on: str
) -> dict[str, Any]:
    """Start a scheduled job; a repair takes a ready puppet off stage."""
    actor = require_actor(actor)
    started = parse_date(started_on, "started_on")
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"maintenance {job['code']} is {job['status']} and cannot start",
            code="bad_maintenance_transition",
        )
    puppet = _puppet_by_id(conn, int(job["puppet_id"]))
    _refuse_retired(puppet, "maintenance")
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_maintenance SET status = 'in_progress'," " started_on = ? WHERE id = ?",
            (started.isoformat(), job["id"]),
        )
        moved = False
        if job["kind"] == "repair" and puppet["status"] == "ready":
            conn.execute("UPDATE puppets SET status = 'in_repair' WHERE id = ?", (puppet["id"],))
            moved = True
        audit.record(
            conn,
            actor,
            "puppetry.maintenance_start",
            "puppet_maintenance",
            int(job["id"]),
            {"code": job["code"], "puppet": puppet["code"], "puppet_to_repair": moved},
        )
    return get_maintenance(conn, code)


def complete_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    completed_on: str,
    cost_cents: int | None = None,
) -> dict[str, Any]:
    """Complete an in-progress job at its actual cost.

    ``cost_cents``, when given, replaces the scheduled estimate as
    the actual spend. Completing an inspection stamps the puppet's
    ``last_inspected_on``. Completing a repair returns an in-repair
    puppet to ``in_build`` (never straight to ready) when no other
    major/critical damage is open and no other repair is still in
    progress; the ready gate must be passed again from there.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"maintenance {job['code']} is {job['status']} and cannot complete",
            code="bad_maintenance_transition",
        )
    if completed.isoformat() < str(job["started_on"]):
        raise ValidationError(
            "completed_on must not precede started_on", code="bad_maintenance_dates"
        )
    puppet = _puppet_by_id(conn, int(job["puppet_id"]))
    actual = int(job["cost_cents"]) if cost_cents is None else cost_cents
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), actual, job["id"]),
        )
        puppet_to: str | None = None
        if job["kind"] == "inspection":
            current = puppet["last_inspected_on"]
            if current is None or completed.isoformat() > str(current):
                conn.execute(
                    "UPDATE puppets SET last_inspected_on = ? WHERE id = ?",
                    (completed.isoformat(), puppet["id"]),
                )
        if job["kind"] == "repair" and puppet["status"] == "in_repair":
            open_damage = _open_damage(conn, int(puppet["id"]), ("major", "critical"))
            other_repairs = conn.execute(
                "SELECT COUNT(*) AS n FROM puppet_maintenance"
                " WHERE puppet_id = ? AND kind = 'repair'"
                " AND status = 'in_progress' AND id <> ?",
                (puppet["id"], job["id"]),
            ).fetchone()["n"]
            if not open_damage and not int(other_repairs):
                conn.execute(
                    "UPDATE puppets SET status = 'in_build' WHERE id = ?",
                    (puppet["id"],),
                )
                puppet_to = "in_build"
        audit.record(
            conn,
            actor,
            "puppetry.maintenance_complete",
            "puppet_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "puppet": puppet["code"],
                "cost_cents": actual,
                "puppet_to": puppet_to,
            },
        )
    return get_maintenance(conn, code)


def cancel_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a scheduled or in-progress job.

    Cancelling a repair that already took a puppet into ``in_repair``
    leaves the puppet there: the workshop decides when it is fit,
    via another repair or the ready gate.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] not in ("scheduled", "in_progress"):
        raise StateError(
            f"maintenance {job['code']} is {job['status']} and cannot be cancelled",
            code="bad_maintenance_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_maintenance SET status = 'cancelled' WHERE id = ?",
            (job["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.maintenance_cancel",
            "puppet_maintenance",
            int(job["id"]),
            {"code": job["code"], "from": job["status"]},
        )
    return get_maintenance(conn, code)


# ------------------------------------------------------------------- damage


def _insert_damage(
    conn: sqlite3.Connection,
    *,
    code: str,
    puppet_id: int,
    performance_id: int | None,
    reported_by: str,
    severity: str,
    description: str,
    repair_cost_cents: int,
    notes: str,
) -> int:
    cursor = conn.execute(
        "INSERT INTO puppet_damage (code, puppet_id, performance_id,"
        " reported_by, severity, description, repair_cost_cents, notes)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            puppet_id,
            performance_id,
            reported_by,
            severity,
            description,
            repair_cost_cents,
            notes,
        ),
    )
    return int(cursor.lastrowid or 0)


def add_damage(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    puppet_code: str,
    reported_by: str,
    severity: str,
    description: str,
    performance_id: int | None = None,
    repair_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Report damage; critical damage takes the puppet off stage at once.

    Confirmed assignments are not cancelled behind the department's
    back: they surface in readiness and the digest until cancelled
    or the puppet is fit again. Planned assignments simply cannot
    be confirmed while major/critical damage is open.
    """
    actor = require_actor(actor)
    damage_code = clean_code(code, "damage code")
    choice(severity, DAMAGE_SEVERITIES, "severity")
    bounded_cents(repair_cost_cents, "repair_cost_cents", maximum=MAX_VALUE_CENTS)
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "damage reports")
    if performance_id is not None:
        _performance(conn, performance_id)
    with mutate(conn):
        if conn.execute("SELECT id FROM puppet_damage WHERE code = ?", (damage_code,)).fetchone():
            raise ConflictError(
                f"puppet damage {damage_code} already exists",
                code="puppet_damage_exists",
            )
        damage_id = _insert_damage(
            conn,
            code=damage_code,
            puppet_id=int(puppet["id"]),
            performance_id=performance_id,
            reported_by=clean_text(reported_by, "reported_by", max_length=120),
            severity=severity,
            description=clean_text(description, "description", max_length=1000),
            repair_cost_cents=repair_cost_cents,
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
        moved = False
        if severity == "critical" and puppet["status"] in ("ready", "in_build"):
            conn.execute("UPDATE puppets SET status = 'in_repair' WHERE id = ?", (puppet["id"],))
            moved = True
        audit.record(
            conn,
            actor,
            "puppetry.damage_add",
            "puppet_damage",
            damage_id,
            {
                "code": damage_code,
                "puppet": puppet["code"],
                "severity": severity,
                "puppet_to_repair": moved,
            },
        )
    return get_damage(conn, damage_code)


def get_damage(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One damage report with puppet and performance resolved."""
    return _damage_record(conn, code)


def list_damage(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """Damage reports by code, optionally filtered."""
    if status is not None:
        choice(status, DAMAGE_STATUSES, "status")
    if severity is not None:
        choice(severity, DAMAGE_SEVERITIES, "severity")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("d.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if status is not None:
        clauses.append("d.status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("d.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT d.code FROM puppet_damage d {where} ORDER BY d.code", params
    ).fetchall()
    return [get_damage(conn, str(row["code"])) for row in rows]


def start_damage_repair(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open damage report into repair."""
    actor = require_actor(actor)
    damage = _damage_record(conn, code)
    if damage["status"] != "open":
        raise StateError(
            f"damage {damage['code']} is {damage['status']}",
            code="bad_damage_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_damage SET status = 'in_repair' WHERE id = ?",
            (damage["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.damage_start_repair",
            "puppet_damage",
            int(damage["id"]),
            {"code": damage["code"]},
        )
    return get_damage(conn, code)


def repair_damage(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    resolved_on: str,
    repair_cost_cents: int | None = None,
) -> dict[str, Any]:
    """Mark damage repaired at a recorded cost.

    Major and critical repairs must record what they cost; minor
    damage may honestly be repaired for nothing. Repairing damage
    does not by itself ready the puppet: an in-repair puppet returns
    through a completed repair maintenance (to ``in_build``) or
    passes the ready gate directly once every blocker is clear.
    """
    actor = require_actor(actor)
    resolved = parse_date(resolved_on, "resolved_on")
    if repair_cost_cents is not None:
        bounded_cents(repair_cost_cents, "repair_cost_cents", maximum=MAX_VALUE_CENTS)
    damage = _damage_record(conn, code)
    if damage["status"] not in OPEN_DAMAGE_STATUSES:
        raise StateError(
            f"damage {damage['code']} is {damage['status']} and cannot be repaired",
            code="bad_damage_transition",
        )
    actual = int(damage["repair_cost_cents"]) if repair_cost_cents is None else repair_cost_cents
    if damage["severity"] in ("major", "critical") and actual <= 0:
        raise ValidationError(
            f"{damage['severity']} damage repair must record a repair cost",
            code="repair_cost_required",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_damage SET status = 'repaired', resolved_on = ?,"
            " repair_cost_cents = ? WHERE id = ?",
            (resolved.isoformat(), actual, damage["id"]),
        )
        audit.record(
            conn,
            actor,
            "puppetry.damage_repair",
            "puppet_damage",
            int(damage["id"]),
            {"code": damage["code"], "repair_cost_cents": actual},
        )
    return get_damage(conn, code)


def write_off_damage(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    resolved_on: str,
    repair_cost_cents: int | None = None,
) -> dict[str, Any]:
    """Write damage off; the puppet is retired with it."""
    actor = require_actor(actor)
    resolved = parse_date(resolved_on, "resolved_on")
    if repair_cost_cents is not None:
        bounded_cents(repair_cost_cents, "repair_cost_cents", maximum=MAX_VALUE_CENTS)
    damage = _damage_record(conn, code)
    if damage["status"] not in OPEN_DAMAGE_STATUSES:
        raise StateError(
            f"damage {damage['code']} is {damage['status']}" " and cannot be written off",
            code="bad_damage_transition",
        )
    actual = int(damage["repair_cost_cents"]) if repair_cost_cents is None else repair_cost_cents
    puppet = _puppet_by_id(conn, int(damage["puppet_id"]))
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_damage SET status = 'written_off', resolved_on = ?,"
            " repair_cost_cents = ? WHERE id = ?",
            (resolved.isoformat(), actual, damage["id"]),
        )
        conn.execute("UPDATE puppets SET status = 'retired' WHERE id = ?", (puppet["id"],))
        audit.record(
            conn,
            actor,
            "puppetry.damage_write_off",
            "puppet_damage",
            int(damage["id"]),
            {"code": damage["code"], "puppet": puppet["code"]},
        )
    return get_damage(conn, code)


# --------------------------------------------------------------- rehearsals


def add_rehearsal(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    puppet_code: str,
    starts_at: str,
    ends_at: str,
    room: str,
    focus: str = "manipulation",
    notes: str = "",
) -> dict[str, Any]:
    """Book a puppet rehearsal; puppet and room are single-booked."""
    actor = require_actor(actor)
    rehearsal_code = clean_code(code, "rehearsal code")
    choice(focus, REHEARSAL_FOCUSES, "focus")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_rehearsal_times")
    clean_room = clean_text(room, "room", max_length=120)
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "rehearsals")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM puppet_rehearsals WHERE code = ?", (rehearsal_code,)
        ).fetchone():
            raise ConflictError(
                f"puppet rehearsal {rehearsal_code} already exists",
                code="puppet_rehearsal_exists",
            )
        rows = conn.execute(
            "SELECT r.*, p.code AS puppet_code FROM puppet_rehearsals r"
            " JOIN puppets p ON p.id = r.puppet_id"
            " WHERE r.status = 'scheduled' AND r.starts_at < ? AND ? < r.ends_at"
            " ORDER BY r.starts_at, r.code",
            (format_datetime(ends), format_datetime(starts)),
        ).fetchall()
        for row in rows:
            other = dict(row)
            if int(other["puppet_id"]) == int(puppet["id"]):
                raise ConflictError(
                    f"puppet {puppet['code']} already rehearses in {other['code']}"
                    f" ({other['starts_at']} to {other['ends_at']})",
                    code="puppet_double_booked",
                )
            if str(other["room"]).lower() == clean_room.lower():
                raise ConflictError(
                    f"room {clean_room} is taken by rehearsal {other['code']}"
                    f" ({other['starts_at']} to {other['ends_at']})",
                    code="room_double_booked",
                )
        cursor = conn.execute(
            "INSERT INTO puppet_rehearsals (code, puppet_id, starts_at, ends_at,"
            " room, focus, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                rehearsal_code,
                puppet["id"],
                format_datetime(starts),
                format_datetime(ends),
                clean_room,
                focus,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.rehearsal_add",
            "puppet_rehearsal",
            int(cursor.lastrowid or 0),
            {"code": rehearsal_code, "puppet": puppet["code"], "room": clean_room},
        )
    return get_rehearsal(conn, rehearsal_code)


def get_rehearsal(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One rehearsal with its attendees resolved."""
    rehearsal = _rehearsal_record(conn, code)
    rows = conn.execute(
        "SELECT a.*, pe.code AS person_code, pe.name AS person_name"
        " FROM puppet_rehearsal_attendees a JOIN people pe ON pe.id = a.person_id"
        " WHERE a.rehearsal_id = ? ORDER BY pe.code",
        (rehearsal["id"],),
    ).fetchall()
    rehearsal["attendees"] = [dict(row) for row in rows]
    rehearsal["attendee_count"] = len(rows)
    return rehearsal


def list_rehearsals(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    status: str | None = None,
    room: str | None = None,
) -> list[dict[str, Any]]:
    """Rehearsals in start order, optionally filtered."""
    if status is not None:
        choice(status, REHEARSAL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("r.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    if room is not None:
        clauses.append("lower(r.room) = lower(?)")
        params.append(clean_text(room, "room", max_length=120))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.code FROM puppet_rehearsals r {where}" " ORDER BY r.starts_at, r.code",
        params,
    ).fetchall()
    return [get_rehearsal(conn, str(row["code"])) for row in rows]


def add_rehearsal_attendee(
    conn: sqlite3.Connection,
    actor: str,
    rehearsal_code: str,
    person_code: str,
    *,
    notes: str = "",
) -> dict[str, Any]:
    """Add an attendee: an operator of the puppet, or its builder."""
    actor = require_actor(actor)
    rehearsal = _rehearsal_record(conn, rehearsal_code)
    if rehearsal["status"] != "scheduled":
        raise StateError(
            f"rehearsal {rehearsal['code']} is {rehearsal['status']};"
            " its attendee list is closed",
            code="rehearsal_not_scheduled",
        )
    puppet = _puppet_by_id(conn, int(rehearsal["puppet_id"]))
    person = _active_person(conn, person_code, "attendee")
    is_operator = conn.execute(
        "SELECT id FROM puppet_operators WHERE puppet_id = ? AND person_id = ?",
        (puppet["id"], person["id"]),
    ).fetchone()
    if is_operator is None and puppet["builder_person_id"] != person["id"]:
        raise StateError(
            f"{person['code']} neither operates nor built {puppet['code']};"
            " rehearsal attendees are its operators or builder",
            code="attendee_not_operator",
        )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM puppet_rehearsal_attendees" " WHERE rehearsal_id = ? AND person_id = ?",
            (rehearsal["id"], person["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already attends rehearsal {rehearsal['code']}",
                code="rehearsal_attendee_exists",
            )
        cursor = conn.execute(
            "INSERT INTO puppet_rehearsal_attendees (rehearsal_id, person_id, notes)"
            " VALUES (?, ?, ?)",
            (
                rehearsal["id"],
                person["id"],
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.rehearsal_attendee_add",
            "puppet_rehearsal",
            int(rehearsal["id"]),
            {
                "code": rehearsal["code"],
                "person": person["code"],
                "attendee_id": int(cursor.lastrowid or 0),
            },
        )
    return get_rehearsal(conn, rehearsal_code)


def complete_rehearsal(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Complete a scheduled rehearsal."""
    actor = require_actor(actor)
    rehearsal = _rehearsal_record(conn, code)
    if rehearsal["status"] != "scheduled":
        raise StateError(
            f"rehearsal {rehearsal['code']} is {rehearsal['status']}",
            code="bad_rehearsal_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_rehearsals SET status = 'completed' WHERE id = ?",
            (rehearsal["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.rehearsal_complete",
            "puppet_rehearsal",
            int(rehearsal["id"]),
            {"code": rehearsal["code"]},
        )
    return get_rehearsal(conn, code)


def cancel_rehearsal(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled rehearsal, with a reason."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    rehearsal = _rehearsal_record(conn, code)
    if rehearsal["status"] != "scheduled":
        raise StateError(
            f"rehearsal {rehearsal['code']} is {rehearsal['status']}" " and cannot be cancelled",
            code="bad_rehearsal_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_rehearsals SET status = 'cancelled'," " cancel_reason = ? WHERE id = ?",
            (clean_reason, rehearsal["id"]),
        )
        audit.record(
            conn,
            actor,
            "puppetry.rehearsal_cancel",
            "puppet_rehearsal",
            int(rehearsal["id"]),
            {"code": rehearsal["code"], "reason": clean_reason},
        )
    return get_rehearsal(conn, code)


# ---------------------------------------------------------------- transport


def add_transport(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    puppet_code: str,
    from_location: str,
    to_location: str,
    departs_at: str,
    arrives_at: str,
    crate_code: str = "",
    condition_out: str = "good",
    notes: str = "",
) -> dict[str, Any]:
    """Plan one puppet movement; giant/marionette kinds travel crated."""
    actor = require_actor(actor)
    transport_code = clean_code(code, "transport code")
    choice(condition_out, TRANSPORT_CONDITIONS, "condition_out")
    departs = parse_datetime(departs_at, "departs_at")
    arrives = parse_datetime(arrives_at, "arrives_at")
    if arrives < departs:
        raise ValidationError("arrives_at must not precede departs_at", code="bad_transport_times")
    clean_crate = clean_code(crate_code, "crate_code") if crate_code.strip() else ""
    puppet = _puppet_record(conn, puppet_code)
    _refuse_retired(puppet, "transport")
    if puppet["kind"] in CRATE_REQUIRED_KINDS and not clean_crate:
        raise ValidationError(
            f"a {puppet['kind']} puppet travels in a crate; name the crate_code",
            code="crate_required",
        )
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM puppet_transport WHERE code = ?", (transport_code,)
        ).fetchone():
            raise ConflictError(
                f"puppet transport {transport_code} already exists",
                code="puppet_transport_exists",
            )
        overlap = _transport_overlap(conn, int(puppet["id"]), departs, arrives)
        # A zero-length window still conflicts with a movement covering
        # that instant; the strict overlap test above misses instants.
        if overlap is None and departs == arrives:
            row = conn.execute(
                "SELECT * FROM puppet_transport WHERE puppet_id = ?"
                " AND status IN ('planned', 'in_transit')"
                " AND departs_at <= ? AND ? <= arrives_at ORDER BY departs_at LIMIT 1",
                (puppet["id"], format_datetime(departs), format_datetime(departs)),
            ).fetchone()
            overlap = dict(row) if row is not None else None
        if overlap is not None:
            raise ConflictError(
                f"puppet {puppet['code']} is already in transport"
                f" {overlap['code']} ({overlap['departs_at']} to"
                f" {overlap['arrives_at']})",
                code="puppet_double_booked",
            )
        cursor = conn.execute(
            "INSERT INTO puppet_transport (code, puppet_id, from_location,"
            " to_location, crate_code, departs_at, arrives_at, condition_out,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                transport_code,
                puppet["id"],
                clean_text(from_location, "from_location", max_length=200),
                clean_text(to_location, "to_location", max_length=200),
                clean_crate,
                format_datetime(departs),
                format_datetime(arrives),
                condition_out,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "puppetry.transport_add",
            "puppet_transport",
            int(cursor.lastrowid or 0),
            {"code": transport_code, "puppet": puppet["code"], "crate": clean_crate},
        )
    return get_transport(conn, transport_code)


def get_transport(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One transport movement with its puppet resolved."""
    return _transport_record(conn, code)


def list_transports(
    conn: sqlite3.Connection,
    *,
    puppet_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Transports in departure order, optionally filtered."""
    if status is not None:
        choice(status, TRANSPORT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if puppet_code is not None:
        clauses.append("t.puppet_id = ?")
        params.append(_puppet_record(conn, puppet_code)["id"])
    if status is not None:
        clauses.append("t.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT t.code FROM puppet_transport t {where}" " ORDER BY t.departs_at, t.code",
        params,
    ).fetchall()
    return [get_transport(conn, str(row["code"])) for row in rows]


def depart_transport(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a planned transport on its way.

    Refused while a confirmed assignment's performance window falls
    inside the transit window: the puppet cannot be on stage and on
    the road at once.
    """
    actor = require_actor(actor)
    transport = _transport_record(conn, code)
    if transport["status"] != "planned":
        raise StateError(
            f"transport {transport['code']} is {transport['status']}" " and cannot depart",
            code="bad_transport_transition",
        )
    departs = parse_datetime(str(transport["departs_at"]))
    arrives = parse_datetime(str(transport["arrives_at"]))
    for other in _live_assignment_windows(conn, puppet_id=int(transport["puppet_id"])):
        if other["status"] != "confirmed":
            continue
        starts = parse_datetime(str(other["window_starts_at"]))
        ends = parse_datetime(str(other["window_ends_at"]))
        if _overlaps(departs, arrives, starts, ends):
            raise StateError(
                f"puppet {transport['puppet_code']} is confirmed in assignment"
                f" {other['code']} ({other['window_starts_at']} to"
                f" {other['window_ends_at']}) inside this transit window",
                code="puppet_on_stage",
            )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_transport SET status = 'in_transit' WHERE id = ?",
            (transport["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.transport_depart",
            "puppet_transport",
            int(transport["id"]),
            {"code": transport["code"], "puppet": transport["puppet_code"]},
        )
    return get_transport(conn, code)


def arrive_transport(
    conn: sqlite3.Connection, actor: str, code: str, *, condition_in: str
) -> dict[str, Any]:
    """Record arrival and the condition the puppet arrived in.

    Arriving damaged after leaving good or worn auto-creates an open
    major damage report (``DMG-<transport>``, numbered if taken) in
    the actor's name and moves the puppet to ``in_repair`` -- unless
    it was retired mid-transit, in which case the report is still
    filed but retirement stands.
    """
    actor = require_actor(actor)
    choice(condition_in, TRANSPORT_CONDITIONS, "condition_in")
    transport = _transport_record(conn, code)
    if transport["status"] != "in_transit":
        raise StateError(
            f"transport {transport['code']} is {transport['status']}" " and cannot arrive",
            code="bad_transport_transition",
        )
    puppet = _puppet_by_id(conn, int(transport["puppet_id"]))
    damaged_in_transit = condition_in == "damaged" and transport["condition_out"] in (
        "good",
        "worn",
    )
    damage_code: str | None = None
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_transport SET status = 'arrived', condition_in = ?" " WHERE id = ?",
            (condition_in, transport["id"]),
        )
        if damaged_in_transit:
            base = f"DMG-{transport['code']}"[:32]
            damage_code = base
            suffix = 2
            while conn.execute(
                "SELECT id FROM puppet_damage WHERE code = ?", (damage_code,)
            ).fetchone():
                tail = f"-{suffix}"
                damage_code = base[: 32 - len(tail)] + tail
                suffix += 1
            damage_id = _insert_damage(
                conn,
                code=damage_code,
                puppet_id=int(puppet["id"]),
                performance_id=None,
                reported_by=actor,
                severity="major",
                description=(
                    f"Arrived damaged on transport {transport['code']}"
                    f" ({transport['from_location']} to"
                    f" {transport['to_location']}); left"
                    f" {transport['condition_out']}."
                ),
                repair_cost_cents=0,
                notes="",
            )
            if puppet["status"] != "retired":
                conn.execute(
                    "UPDATE puppets SET status = 'in_repair' WHERE id = ?",
                    (puppet["id"],),
                )
            audit.record(
                conn,
                actor,
                "puppetry.damage_add",
                "puppet_damage",
                damage_id,
                {
                    "code": damage_code,
                    "puppet": puppet["code"],
                    "severity": "major",
                    "transport": transport["code"],
                },
            )
        audit.record(
            conn,
            actor,
            "puppetry.transport_arrive",
            "puppet_transport",
            int(transport["id"]),
            {
                "code": transport["code"],
                "puppet": puppet["code"],
                "condition_in": condition_in,
                "damage_code": damage_code,
            },
        )
    result = get_transport(conn, code)
    result["damage_code"] = damage_code
    result["puppet_status"] = _puppet_by_id(conn, int(puppet["id"]))["status"]
    return result


def cancel_transport(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a planned transport; one on the road cannot be cancelled."""
    actor = require_actor(actor)
    transport = _transport_record(conn, code)
    if transport["status"] != "planned":
        raise StateError(
            f"transport {transport['code']} is {transport['status']}" " and cannot be cancelled",
            code="bad_transport_transition",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE puppet_transport SET status = 'cancelled' WHERE id = ?",
            (transport["id"],),
        )
        audit.record(
            conn,
            actor,
            "puppetry.transport_cancel",
            "puppet_transport",
            int(transport["id"]),
            {"code": transport["code"]},
        )
    return get_transport(conn, code)


# ------------------------------------------------------------------ reports


def readiness(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Show-readiness of every puppet assigned to one performance.

    Planned and confirmed assignments are judged. Blockers: the
    assignment itself unconfirmed, the puppet not ``ready``, no
    certified lead named, broken controls, open major/critical
    damage, inspection not current on the performance date, and a
    live transport overlapping the performance window. Worn
    controls and open minor damage are warnings. ``ready`` is true
    only when at least one puppet is assigned and none is blocked.
    """
    performance = _performance(conn, performance_id)
    starts, ends = _performance_window(performance)
    entries: list[dict[str, Any]] = []
    for assignment in list_assignments(conn, performance_id=performance_id):
        if assignment["status"] not in LIVE_ASSIGNMENT_STATUSES:
            continue
        puppet = _puppet_by_id(conn, int(assignment["puppet_id"]))
        blockers: list[dict[str, str]] = []
        warnings: list[dict[str, str]] = []
        if assignment["status"] != "confirmed":
            blockers.append(
                {
                    "code": "assignment_unconfirmed",
                    "message": f"assignment {assignment['code']} is not confirmed",
                }
            )
        if puppet["status"] != "ready":
            blockers.append(
                {
                    "code": "puppet_not_ready",
                    "message": f"puppet {puppet['code']} is {puppet['status']}",
                }
            )
        lead_id = assignment["lead_operator_person_id"]
        if lead_id is None or not _certified_lead(conn, int(puppet["id"]), int(lead_id)):
            blockers.append(
                {
                    "code": "no_certified_lead",
                    "message": "no certified lead operator named",
                }
            )
        broken = _controls_by_status(conn, int(puppet["id"]), "broken")
        if broken:
            blockers.append(
                {
                    "code": "broken_controls",
                    "message": f"broken control(s): {', '.join(broken)}",
                }
            )
        worn = _controls_by_status(conn, int(puppet["id"]), "worn")
        if worn:
            warnings.append(
                {
                    "code": "worn_controls",
                    "message": f"worn control(s): {', '.join(worn)}",
                }
            )
        serious = _open_damage(conn, int(puppet["id"]), ("major", "critical"))
        if serious:
            named = ", ".join(f"{row['code']} ({row['severity']})" for row in serious)
            blockers.append(
                {
                    "code": "open_damage",
                    "message": f"open major/critical damage: {named}",
                }
            )
        minor = _open_damage(conn, int(puppet["id"]), ("minor",))
        if minor:
            named = ", ".join(str(row["code"]) for row in minor)
            warnings.append({"code": "minor_damage", "message": f"open minor damage: {named}"})
        due = inspection_due_on(puppet)
        if due is None:
            blockers.append({"code": "never_inspected", "message": "never inspected"})
        elif starts.date() > due:
            blockers.append(
                {
                    "code": "inspection_overdue",
                    "message": (
                        f"inspection runs out {due.isoformat()}, before the"
                        f" {starts.date().isoformat()} performance"
                    ),
                }
            )
        transport = _transport_overlap(conn, int(puppet["id"]), starts, ends)
        if transport is not None:
            blockers.append(
                {
                    "code": "puppet_in_transit",
                    "message": (
                        f"in transport {transport['code']}"
                        f" ({transport['departs_at']} to {transport['arrives_at']})"
                    ),
                }
            )
        entries.append(
            {
                "assignment_code": assignment["code"],
                "assignment_status": assignment["status"],
                "puppet_code": puppet["code"],
                "puppet_name": puppet["name"],
                "puppet_status": puppet["status"],
                "lead_operator_code": assignment["lead_operator_code"],
                "blockers": blockers,
                "warnings": warnings,
                "ready": not blockers,
            }
        )
    blocked = [entry for entry in entries if entry["blockers"]]
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "window_ends_at": format_datetime(ends),
        "performance_status": performance["status"],
        "assignments": entries,
        "assigned_count": len(entries),
        "blocked_count": len(blocked),
        "warning_count": sum(len(entry["warnings"]) for entry in entries),
        "ready": bool(entries) and not blocked,
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = INSPECTION_DUE_WINDOW_DAYS,
) -> dict[str, Any]:
    """Overdue and soon-due inspections across the live fleet.

    Retired puppets are excluded. A puppet never inspected is
    overdue with ``days_overdue`` null (there is no due date to
    count from); otherwise overdue counts whole days past the due
    date, and due-soon covers the next ``within_days`` inclusive.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM puppets WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        puppet = _puppet_record(conn, str(row["code"]))
        due = inspection_due_on(puppet)
        entry: dict[str, Any] = {
            "puppet_code": puppet["code"],
            "puppet_name": puppet["name"],
            "status": puppet["status"],
            "last_inspected_on": puppet["last_inspected_on"],
            "inspection_interval_days": puppet["inspection_interval_days"],
            "due_on": due.isoformat() if due is not None else None,
            "days_overdue": None,
            "days_until_due": None,
        }
        if due is None:
            overdue.append(entry)
        elif day > due:
            entry["days_overdue"] = (day - due).days
            overdue.append(entry)
        elif (due - day).days <= within_days:
            entry["days_until_due"] = (due - day).days
            due_soon.append(entry)
    overdue.sort(key=lambda item: (item["due_on"] is not None, item["due_on"] or ""))
    due_soon.sort(key=lambda item: str(item["due_on"]))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Fleet digest: value, spend, damage, inspections, diary risks.

    Fleet value counts the live (non-retired) fleet. Maintenance
    spend is completed work only. Upcoming transports depart inside
    the next fourteen days; unconfirmed assignments are planned
    assignments to performances starting inside the next seven days.
    Confirmed assignments are flagged at risk when later events --
    the puppet leaving ``ready``, broken controls, open
    major/critical damage -- put the booking in doubt.
    """
    day = parse_date(as_of, "as_of")
    counts = {status: 0 for status in PUPPET_STATUSES}
    total_value = 0
    repair_value = 0
    for row in conn.execute("SELECT status, value_cents FROM puppets").fetchall():
        counts[str(row["status"])] += 1
        if row["status"] != "retired":
            total_value += int(row["value_cents"])
        if row["status"] == "in_repair":
            repair_value += int(row["value_cents"])
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM puppet_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM puppet_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in DAMAGE_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM puppet_damage"
        " WHERE status IN ('open', 'in_repair') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    inspections = inspection_report(conn, as_of=day.isoformat())
    horizon = day + timedelta(days=14)
    upcoming = [
        transport
        for transport in list_transports(conn)
        if transport["status"] in LIVE_TRANSPORT_STATUSES
        and day.isoformat() <= str(transport["departs_at"])[:10] < horizon.isoformat()
    ]
    week_end = format_datetime(datetime(day.year, day.month, day.day) + timedelta(days=7))
    day_start = f"{day.isoformat()}T00:00"
    unconfirmed = []
    at_risk = []
    for assignment in list_assignments(conn):
        if assignment["performance_status"] in ("cancelled", "performed"):
            continue
        if (
            assignment["status"] == "planned"
            and day_start <= str(assignment["window_starts_at"]) < week_end
        ):
            unconfirmed.append(assignment)
        if assignment["status"] == "confirmed":
            puppet = _puppet_by_id(conn, int(assignment["puppet_id"]))
            reasons: list[str] = []
            if puppet["status"] != "ready":
                reasons.append(f"puppet is {puppet['status']}")
            broken = _controls_by_status(conn, int(puppet["id"]), "broken")
            if broken:
                reasons.append(f"broken control(s): {', '.join(broken)}")
            serious = _open_damage(conn, int(puppet["id"]), ("major", "critical"))
            if serious:
                named = ", ".join(f"{row['code']} ({row['severity']})" for row in serious)
                reasons.append(f"open major/critical damage: {named}")
            if reasons:
                at_risk.append({**assignment, "risk_reasons": reasons})
    attention = inspections["overdue_count"] + open_by_severity["critical"] + len(at_risk)
    return {
        "as_of": day.isoformat(),
        "puppet_counts": counts,
        "fleet_count": sum(counts.values()) - counts["retired"],
        "total_value_cents": total_value,
        "value_in_repair_cents": repair_value,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_damage_by_severity": open_by_severity,
        "open_damage_count": sum(open_by_severity.values()),
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "due_soon_inspection_count": inspections["due_soon_count"],
        "upcoming_transports": upcoming,
        "upcoming_transport_count": len(upcoming),
        "unconfirmed_assignments": unconfirmed,
        "unconfirmed_count": len(unconfirmed),
        "confirmed_at_risk": at_risk,
        "confirmed_at_risk_count": len(at_risk),
        "attention_count": attention,
    }
