"""Scenic builds: workshops, set elements, tasks, costs and sign-offs.

A set is built, not bought off a shelf. Each **element** (a flat, a
platform, a staircase, a flown piece) belongs to a production and
walks a lifecycle: ``designed -> in_build -> painting -> ready ->
installed -> struck -> stored`` (or ``disposed``). An element only
becomes ``ready`` when every build **task** on it is done, and it
only goes on stage -- a completed ``fit_up`` **move** -- when the
safety **sign-offs** its kind demands are in place and unexpired:
structural for anything people stand on, rigging for anything that
flies, fire for everything that faces the audience. A failed
sign-off blocks installation until a later pass supersedes it.

Work happens in **workshops** with a bench capacity: only so many
elements can be in build or paint at once, so starting one more is
refused rather than silently over-committing the shop. Money is
tracked per element as estimated versus actual **costs**
(materials, labour, hire, transport), so a production's build
report shows the variance while there is still time to act on it,
alongside overdue tasks and elements that are ready but unsigned.

Striking an installed element and storing a struck one are moves
too, with crew sizes and locations, so the storage report can say
where every flat actually is.
"""

from __future__ import annotations

import sqlite3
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

WORKSHOP_KINDS = ("carpentry", "paint", "metalwork", "props", "combined")
WORKSHOP_STATUSES = ("active", "maintenance", "closed")
ELEMENT_KINDS = (
    "flat",
    "platform",
    "staircase",
    "door",
    "window",
    "furniture_piece",
    "flown_piece",
    "revolve_section",
    "truck",
    "wall",
    "other",
)
ELEMENT_STATUSES = (
    "designed",
    "in_build",
    "painting",
    "ready",
    "installed",
    "struck",
    "stored",
    "disposed",
    "cancelled",
)
FIRE_RATINGS = ("none", "treated", "certified")
TASK_KINDS = ("carpentry", "metalwork", "paint", "finish", "electrical", "rigging", "inspection")
TASK_STATUSES = ("todo", "in_progress", "done", "blocked", "cancelled")
COST_KINDS = ("materials", "labour", "hire", "transport", "other")
SIGNOFF_KINDS = ("structural", "fire", "rigging", "electrical")
SIGNOFF_RESULTS = ("pass", "fail")
MOVE_KINDS = ("fit_up", "strike", "transfer", "store")
MOVE_STATUSES = ("planned", "done", "cancelled")

# Manual lifecycle steps; installed/struck/stored arrive via moves.
ELEMENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "designed": ("in_build", "cancelled"),
    "in_build": ("painting", "ready", "cancelled"),
    "painting": ("in_build", "ready", "cancelled"),
    "ready": ("in_build", "cancelled"),
    "installed": (),
    "struck": ("disposed",),
    "stored": ("disposed", "in_build"),
    "disposed": (),
    "cancelled": (),
}
# Kinds people stand on, and kinds that hang over them.
LOAD_BEARING = ("platform", "staircase", "revolve_section", "truck")
FLOWN = ("flown_piece",)
IN_SHOP = ("in_build", "painting")


def _day(value: str, field: str) -> str:
    return parse_date(value, field).isoformat()


def required_signoffs(kind: str) -> tuple[str, ...]:
    """Safety sign-offs an element kind needs before it goes on stage."""
    required = ["fire"]
    if kind in LOAD_BEARING:
        required.append("structural")
    if kind in FLOWN:
        required.append("rigging")
    return tuple(required)


# ---------------------------------------------------------------- workshops


def _workshop_view(conn: sqlite3.Connection, workshop_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT w.*, v.code AS venue_code,
               (SELECT COUNT(*) FROM scenic_elements e
                 WHERE e.workshop_id = w.id
                   AND e.status IN ('in_build', 'painting')) AS in_shop
          FROM scenic_workshops w
          JOIN venues v ON v.id = w.venue_id
         WHERE w.id = ?
        """,
        (workshop_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"workshop #{workshop_id} does not exist", code="workshop_not_found")
    view["benches_free"] = int(view["bench_capacity"]) - int(view["in_shop"])
    return view


def get_workshop(conn: sqlite3.Connection, venue_code: str, workshop_code: str) -> dict[str, Any]:
    """Fetch one workshop by venue + code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM scenic_workshops WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(workshop_code, "workshop code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"workshop {workshop_code} does not exist at {venue['code']}",
            code="workshop_not_found",
        )
    return _workshop_view(conn, int(row["id"]))


def add_workshop(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    kind: str,
    bench_capacity: int,
) -> dict[str, Any]:
    """Register a workshop with its concurrent-build capacity."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        code = clean_code(code, "workshop code")
        kind = _choice(kind, WORKSHOP_KINDS, "kind")
        bench_capacity = bounded_int(bench_capacity, "bench_capacity", minimum=1, maximum=100)
        if conn.execute(
            "SELECT 1 FROM scenic_workshops WHERE venue_id = ? AND code = ?", (venue["id"], code)
        ).fetchone():
            raise ConflictError(
                f"workshop {code} already exists at {venue['code']}", code="duplicate_workshop"
            )
        cursor = conn.execute(
            "INSERT INTO scenic_workshops (venue_id, code, name, kind, bench_capacity)"
            " VALUES (?, ?, ?, ?, ?)",
            (venue["id"], code, clean_text(name, "name"), kind, bench_capacity),
        )
        workshop_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "scenic.workshop_add", "scenic_workshop", workshop_id, {"code": code}
        )
    return _workshop_view(conn, workshop_id)


def set_workshop_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, workshop_code: str, *, status: str
) -> dict[str, Any]:
    """Close a workshop only once nothing is on its benches."""
    status = _choice(status, WORKSHOP_STATUSES, "status")
    with mutate(conn):
        workshop = get_workshop(conn, venue_code, workshop_code)
        if workshop["status"] == status:
            raise StateError(
                f"workshop {workshop['code']} is already {status}", code="bad_transition"
            )
        if status == "closed" and int(workshop["in_shop"]) > 0:
            raise StateError(
                f"workshop {workshop['code']} still holds"
                f" {workshop['in_shop']} element(s) in build",
                code="workshop_busy",
            )
        conn.execute(
            "UPDATE scenic_workshops SET status = ? WHERE id = ?", (status, workshop["id"])
        )
        audit.record(
            conn,
            actor,
            "scenic.workshop_status",
            "scenic_workshop",
            int(workshop["id"]),
            {"status": status},
        )
    return _workshop_view(conn, int(workshop["id"]))


def list_workshops(
    conn: sqlite3.Connection, *, venue_code: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List workshops with their current bench load."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("w.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("w.status = ?")
        params.append(_choice(status, WORKSHOP_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT w.id FROM scenic_workshops w {where} ORDER BY w.code", params
    ).fetchall()
    return [_workshop_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- elements


def _element_view(conn: sqlite3.Connection, element_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT e.*, pr.code AS production_code, pr.title AS production_title,
               w.code AS workshop_code, v.code AS venue_code,
               (SELECT COUNT(*) FROM scenic_tasks t
                 WHERE t.element_id = e.id AND t.status != 'cancelled') AS tasks,
               (SELECT COUNT(*) FROM scenic_tasks t
                 WHERE t.element_id = e.id AND t.status = 'done') AS tasks_done,
               (SELECT COALESCE(SUM(c.amount_cents), 0) FROM scenic_costs c
                 WHERE c.element_id = e.id) AS actual_cents
          FROM scenic_elements e
          JOIN productions pr ON pr.id = e.production_id
          LEFT JOIN scenic_workshops w ON w.id = e.workshop_id
          LEFT JOIN venues v ON v.id = w.venue_id
         WHERE e.id = ?
        """,
        (element_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"scenic element #{element_id} does not exist", code="element_not_found"
        )
    view["variance_cents"] = int(view["estimated_cents"]) - int(view["actual_cents"])
    view["required_signoffs"] = list(required_signoffs(str(view["kind"])))
    return view


def get_element(
    conn: sqlite3.Connection, production_code: str, element_code: str
) -> dict[str, Any]:
    """Fetch one element by production + code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM scenic_elements WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(element_code, "element code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"element {element_code} does not exist on {production['code']}",
            code="element_not_found",
        )
    return _element_view(conn, int(row["id"]))


def add_element(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    name: str,
    kind: str,
    estimated_cents: int = 0,
    width_mm: int = 0,
    depth_mm: int = 0,
    height_mm: int = 0,
    weight_grams: int = 0,
    fire_rating: str = "none",
    notes: str = "",
) -> dict[str, Any]:
    """Register a designed set element for a production."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "element code")
        kind = _choice(kind, ELEMENT_KINDS, "kind")
        fire_rating = _choice(fire_rating, FIRE_RATINGS, "fire_rating")
        estimated_cents = bounded_int(
            estimated_cents, "estimated_cents", minimum=0, maximum=100_000_000
        )
        for field, value in (
            ("width_mm", width_mm),
            ("depth_mm", depth_mm),
            ("height_mm", height_mm),
        ):
            bounded_int(value, field, minimum=0, maximum=100_000)
        weight_grams = bounded_int(weight_grams, "weight_grams", minimum=0, maximum=10_000_000)
        if kind in FLOWN and weight_grams == 0:
            raise ValidationError(
                "a flown piece needs a recorded weight before anyone rigs it",
                code="weight_required",
            )
        if conn.execute(
            "SELECT 1 FROM scenic_elements WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"element {code} already exists on {production['code']}", code="duplicate_element"
            )
        cursor = conn.execute(
            "INSERT INTO scenic_elements (production_id, code, name, kind,"
            " estimated_cents, width_mm, depth_mm, height_mm, weight_grams,"
            " fire_rating, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                code,
                clean_text(name, "name"),
                kind,
                estimated_cents,
                width_mm,
                depth_mm,
                height_mm,
                weight_grams,
                fire_rating,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        element_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "scenic.element_add",
            "scenic_element",
            element_id,
            {"code": code, "kind": kind, "production": production["code"]},
        )
    return _element_view(conn, element_id)


def _check_workshop_capacity(conn: sqlite3.Connection, element: dict[str, Any]) -> None:
    workshop_id = element["workshop_id"]
    if workshop_id is None:
        return
    workshop = _workshop_view(conn, int(workshop_id))
    if workshop["status"] != "active":
        raise StateError(
            f"workshop {workshop['code']} is {workshop['status']}", code="workshop_not_active"
        )
    if int(workshop["in_shop"]) >= int(workshop["bench_capacity"]):
        raise ConflictError(
            f"workshop {workshop['code']} is full: {workshop['in_shop']}"
            f" of {workshop['bench_capacity']} benches in use",
            code="workshop_full",
        )


def assign_workshop(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    element_code: str,
    *,
    venue_code: str,
    workshop_code: str,
) -> dict[str, Any]:
    """Send an element to a workshop (capacity bites when building)."""
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        if element["status"] not in ("designed", "in_build", "painting", "ready"):
            raise StateError(
                f"element {element['code']} is {element['status']}", code="element_closed"
            )
        workshop = get_workshop(conn, venue_code, workshop_code)
        if workshop["status"] == "closed":
            raise StateError(f"workshop {workshop['code']} is closed", code="workshop_not_active")
        if element["status"] in IN_SHOP and element["workshop_id"] != workshop["id"]:
            probe = dict(element)
            probe["workshop_id"] = workshop["id"]
            _check_workshop_capacity(conn, probe)
        conn.execute(
            "UPDATE scenic_elements SET workshop_id = ? WHERE id = ?",
            (workshop["id"], element["id"]),
        )
        audit.record(
            conn,
            actor,
            "scenic.element_workshop",
            "scenic_element",
            int(element["id"]),
            {"workshop": workshop["code"]},
        )
    return _element_view(conn, int(element["id"]))


def set_element_status(
    conn: sqlite3.Connection, actor: str, production_code: str, element_code: str, *, status: str
) -> dict[str, Any]:
    """Walk an element through its manual lifecycle steps.

    ``ready`` requires at least one task and every live task done;
    entering the shop respects the workshop's bench capacity.
    """
    status = _choice(status, ELEMENT_STATUSES, "status")
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        allowed = ELEMENT_TRANSITIONS[str(element["status"])]
        if status not in allowed:
            raise StateError(
                f"element {element['code']} is {element['status']};"
                f" it cannot become {status} directly"
                + (
                    " (installed/struck/stored happen through moves)"
                    if status in ("installed", "struck", "stored")
                    else ""
                ),
                code="bad_transition",
            )
        if status == "ready":
            if int(element["tasks"]) == 0:
                raise StateError(
                    f"element {element['code']} has no build tasks; nothing was built",
                    code="no_tasks",
                )
            if int(element["tasks_done"]) < int(element["tasks"]):
                remaining = int(element["tasks"]) - int(element["tasks_done"])
                raise StateError(
                    f"element {element['code']} has {remaining} unfinished task(s)",
                    code="tasks_unfinished",
                )
        if status in IN_SHOP and element["status"] not in IN_SHOP:
            _check_workshop_capacity(conn, element)
        if status == "cancelled":
            open_moves = conn.execute(
                "SELECT COUNT(*) AS n FROM scenic_moves"
                " WHERE element_id = ? AND status = 'planned'",
                (element["id"],),
            ).fetchone()
            if open_moves is not None and int(open_moves["n"]) > 0:
                raise StateError(
                    f"element {element['code']} still has planned moves", code="moves_planned"
                )
        conn.execute("UPDATE scenic_elements SET status = ? WHERE id = ?", (status, element["id"]))
        audit.record(
            conn,
            actor,
            "scenic.element_status",
            "scenic_element",
            int(element["id"]),
            {"status": status},
        )
    return _element_view(conn, int(element["id"]))


def list_elements(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List elements, by production then code."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("e.status = ?")
        params.append(_choice(status, ELEMENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("e.kind = ?")
        params.append(_choice(kind, ELEMENT_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT e.id FROM scenic_elements e
          JOIN productions pr ON pr.id = e.production_id {where}
         ORDER BY pr.code, e.code
        """,
        params,
    ).fetchall()
    return [_element_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- tasks


def _task_view(conn: sqlite3.Connection, task_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT t.*, e.code AS element_code, pr.code AS production_code,
               p.code AS assignee_code, p.name AS assignee_name
          FROM scenic_tasks t
          JOIN scenic_elements e ON e.id = t.element_id
          JOIN productions pr ON pr.id = e.production_id
          LEFT JOIN people p ON p.id = t.assignee_person_id
         WHERE t.id = ?
        """,
        (task_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"scenic task #{task_id} does not exist", code="task_not_found")
    return view


def add_task(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    element_code: str,
    *,
    kind: str,
    title: str,
    assignee_code: str | None = None,
    planned_minutes: int = 0,
    due_on: str | None = None,
) -> dict[str, Any]:
    """Add a build task to an element still being built."""
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        if element["status"] not in ("designed", "in_build", "painting"):
            raise StateError(
                f"element {element['code']} is {element['status']}; tasks are closed",
                code="element_closed",
            )
        kind = _choice(kind, TASK_KINDS, "kind")
        planned_minutes = bounded_int(
            planned_minutes, "planned_minutes", minimum=0, maximum=100_000
        )
        assignee_id = None
        if assignee_code is not None:
            person = people.get_person(conn, assignee_code)
            if person["status"] != "active":
                raise StateError(f"{person['code']} is inactive", code="person_inactive")
            assignee_id = int(person["id"])
        cursor = conn.execute(
            "INSERT INTO scenic_tasks (element_id, kind, title, assignee_person_id,"
            " planned_minutes, due_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                element["id"],
                kind,
                clean_text(title, "title"),
                assignee_id,
                planned_minutes,
                _day(due_on, "due_on") if due_on is not None else None,
            ),
        )
        task_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "scenic.task_add", "scenic_task", task_id, {"kind": kind})
    return _task_view(conn, task_id)


def set_task_status(
    conn: sqlite3.Connection,
    actor: str,
    task_id: int,
    *,
    status: str,
    completed_on: str | None = None,
    actual_minutes: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Start, block, finish or cancel a build task."""
    status = _choice(status, TASK_STATUSES, "status")
    with mutate(conn):
        task = _task_view(conn, task_id)
        transitions: dict[str, tuple[str, ...]] = {
            "todo": ("in_progress", "blocked", "cancelled"),
            "in_progress": ("done", "blocked", "cancelled"),
            "blocked": ("in_progress", "cancelled"),
            "done": (),
            "cancelled": (),
        }
        if status not in transitions[str(task["status"])]:
            raise StateError(
                f"task #{task_id} is {task['status']}; it cannot become {status}",
                code="bad_transition",
            )
        clean_notes = clean_text(notes, "notes", max_length=500, allow_empty=True)
        if status == "blocked" and not clean_notes:
            raise ValidationError("blocking a task needs a reason in notes", code="reason_required")
        done_on = None
        actual = task["actual_minutes"]
        if status == "done":
            if completed_on is None:
                raise ValidationError("completing a task needs completed_on", code="bad_date")
            done_on = _day(completed_on, "completed_on")
            if actual_minutes is not None:
                actual = bounded_int(actual_minutes, "actual_minutes", minimum=0, maximum=100_000)
        conn.execute(
            "UPDATE scenic_tasks SET status = ?, completed_on = ?,"
            " actual_minutes = ?, notes = ? WHERE id = ?",
            (status, done_on, actual, clean_notes or task["notes"], task_id),
        )
        audit.record(conn, actor, "scenic.task_status", "scenic_task", task_id, {"status": status})
    return _task_view(conn, task_id)


def list_tasks(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    element_code: str | None = None,
    status: str | None = None,
    overdue_as_of: str | None = None,
) -> list[dict[str, Any]]:
    """List build tasks, earliest due first; optionally only overdue."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if element_code is not None:
        clauses.append("e.code = ?")
        params.append(clean_code(element_code, "element code"))
    if status is not None:
        clauses.append("t.status = ?")
        params.append(_choice(status, TASK_STATUSES, "status"))
    if overdue_as_of is not None:
        clauses.append("t.due_on IS NOT NULL AND t.due_on < ?")
        clauses.append("t.status IN ('todo', 'in_progress', 'blocked')")
        params.append(_day(overdue_as_of, "overdue_as_of"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT t.id FROM scenic_tasks t
          JOIN scenic_elements e ON e.id = t.element_id {where}
         ORDER BY t.due_on IS NULL, t.due_on, t.id
        """,
        params,
    ).fetchall()
    return [_task_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- costs


def add_cost(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    element_code: str,
    *,
    kind: str,
    amount_cents: int,
    spent_on: str,
    reference: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record actual spend against an element's estimate."""
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        if element["status"] in ("disposed", "cancelled"):
            raise StateError(
                f"element {element['code']} is {element['status']}", code="element_closed"
            )
        kind = _choice(kind, COST_KINDS, "kind")
        amount_cents = bounded_int(amount_cents, "amount_cents", minimum=1, maximum=100_000_000)
        cursor = conn.execute(
            "INSERT INTO scenic_costs (element_id, kind, amount_cents, spent_on,"
            " reference, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                element["id"],
                kind,
                amount_cents,
                _day(spent_on, "spent_on"),
                clean_text(reference, "reference", max_length=80, allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        cost_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "scenic.cost_add",
            "scenic_cost",
            cost_id,
            {"kind": kind, "amount_cents": amount_cents},
        )
    row = conn.execute(
        """
        SELECT c.*, e.code AS element_code, pr.code AS production_code
          FROM scenic_costs c
          JOIN scenic_elements e ON e.id = c.element_id
          JOIN productions pr ON pr.id = e.production_id
         WHERE c.id = ?
        """,
        (cost_id,),
    ).fetchone()
    view = row_dict(row)
    view = require_not_none(view, "view")
    return view


def list_costs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    element_code: str | None = None,
) -> list[dict[str, Any]]:
    """List recorded costs, oldest spend first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if element_code is not None:
        clauses.append("e.code = ?")
        params.append(clean_code(element_code, "element code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.*, e.code AS element_code, pr.code AS production_code
          FROM scenic_costs c
          JOIN scenic_elements e ON e.id = c.element_id
          JOIN productions pr ON pr.id = e.production_id {where}
         ORDER BY c.spent_on, c.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# ----------------------------------------------------------------- sign-offs


def add_signoff(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    element_code: str,
    *,
    kind: str,
    signer_code: str,
    result: str,
    signed_on: str,
    expires_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a safety sign-off (or a failure that blocks install)."""
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        if element["status"] in ("disposed", "cancelled", "installed"):
            raise StateError(
                f"element {element['code']} is {element['status']}", code="element_closed"
            )
        kind = _choice(kind, SIGNOFF_KINDS, "kind")
        result = _choice(result, SIGNOFF_RESULTS, "result")
        signer = people.get_person(conn, signer_code)
        if signer["status"] != "active":
            raise StateError(f"{signer['code']} is inactive", code="person_inactive")
        signed = _day(signed_on, "signed_on")
        expires = _day(expires_on, "expires_on") if expires_on is not None else None
        if expires is not None and expires < signed:
            raise ValidationError("expires_on is before signed_on", code="bad_date_range")
        cursor = conn.execute(
            "INSERT INTO scenic_signoffs (element_id, kind, signer_person_id, result,"
            " signed_on, expires_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                element["id"],
                kind,
                signer["id"],
                result,
                signed,
                expires,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        signoff_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "scenic.signoff_add",
            "scenic_signoff",
            signoff_id,
            {"kind": kind, "result": result, "signer": signer["code"]},
        )
    return _signoff_view(conn, signoff_id)


def _signoff_view(conn: sqlite3.Connection, signoff_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, e.code AS element_code, pr.code AS production_code,
               p.code AS signer_code, p.name AS signer_name
          FROM scenic_signoffs s
          JOIN scenic_elements e ON e.id = s.element_id
          JOIN productions pr ON pr.id = e.production_id
          JOIN people p ON p.id = s.signer_person_id
         WHERE s.id = ?
        """,
        (signoff_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sign-off #{signoff_id} does not exist", code="signoff_not_found")
    return view


def list_signoffs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    element_code: str | None = None,
) -> list[dict[str, Any]]:
    """List sign-offs, most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if element_code is not None:
        clauses.append("e.code = ?")
        params.append(clean_code(element_code, "element code"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT s.id FROM scenic_signoffs s
          JOIN scenic_elements e ON e.id = s.element_id {where}
         ORDER BY s.signed_on DESC, s.id DESC
        """,
        params,
    ).fetchall()
    return [_signoff_view(conn, int(row["id"])) for row in rows]


def signoff_gaps(conn: sqlite3.Connection, element: dict[str, Any], *, on: str) -> list[str]:
    """Required sign-offs missing, failed or expired for an element.

    The latest record per kind decides: a fail after a pass blocks,
    and a pass after a fail clears. A certified fire rating stands
    in for the fire sign-off.
    """
    day = _day(on, "on")
    gaps: list[str] = []
    for kind in required_signoffs(str(element["kind"])):
        if kind == "fire" and element["fire_rating"] == "certified":
            continue
        row = conn.execute(
            "SELECT result, expires_on FROM scenic_signoffs"
            " WHERE element_id = ? AND kind = ? ORDER BY signed_on DESC, id DESC LIMIT 1",
            (element["id"], kind),
        ).fetchone()
        if row is None:
            gaps.append(f"{kind}: missing")
        elif row["result"] != "pass":
            gaps.append(f"{kind}: failed")
        elif row["expires_on"] is not None and str(row["expires_on"]) < day:
            gaps.append(f"{kind}: expired {row['expires_on']}")
    return gaps


# -------------------------------------------------------------------- moves


def _move_view(conn: sqlite3.Connection, move_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT m.*, e.code AS element_code, e.status AS element_status,
               pr.code AS production_code
          FROM scenic_moves m
          JOIN scenic_elements e ON e.id = m.element_id
          JOIN productions pr ON pr.id = e.production_id
         WHERE m.id = ?
        """,
        (move_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"scenic move #{move_id} does not exist", code="move_not_found")
    return view


# Element status each move kind starts from and lands in.
MOVE_RULES: dict[str, tuple[tuple[str, ...], str]] = {
    "fit_up": (("ready",), "installed"),
    "strike": (("installed",), "struck"),
    "store": (("struck",), "stored"),
    "transfer": (("ready", "struck", "stored"), ""),
}


def plan_move(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    element_code: str,
    *,
    kind: str,
    scheduled_at: str,
    from_location: str = "",
    to_location: str = "",
    crew_size: int = 1,
    notes: str = "",
) -> dict[str, Any]:
    """Plan a fit-up, strike, store or transfer for an element."""
    with mutate(conn):
        element = get_element(conn, production_code, element_code)
        kind = _choice(kind, MOVE_KINDS, "kind")
        starts, _lands = MOVE_RULES[kind]
        if element["status"] not in starts:
            raise StateError(
                f"a {kind} move needs the element {'/'.join(starts)};"
                f" {element['code']} is {element['status']}",
                code="bad_transition",
            )
        crew_size = bounded_int(crew_size, "crew_size", minimum=1, maximum=100)
        if kind == "store" and not to_location.strip():
            raise ValidationError("storing an element needs a to_location", code="empty_field")
        planned = conn.execute(
            "SELECT id FROM scenic_moves WHERE element_id = ? AND status = 'planned'",
            (element["id"],),
        ).fetchone()
        if planned is not None:
            raise ConflictError(
                f"element {element['code']} already has planned move #{planned['id']}",
                code="move_already_planned",
            )
        cursor = conn.execute(
            "INSERT INTO scenic_moves (element_id, kind, scheduled_at, from_location,"
            " to_location, crew_size, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                element["id"],
                kind,
                format_datetime(parse_datetime(scheduled_at, "scheduled_at")),
                clean_text(from_location, "from_location", max_length=120, allow_empty=True),
                clean_text(to_location, "to_location", max_length=120, allow_empty=True),
                crew_size,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        move_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "scenic.move_plan", "scenic_move", move_id, {"kind": kind})
    return _move_view(conn, move_id)


def complete_move(
    conn: sqlite3.Connection, actor: str, move_id: int, *, completed_at: str
) -> dict[str, Any]:
    """Complete a move; fit-up enforces the sign-off gate."""
    with mutate(conn):
        move = _move_view(conn, move_id)
        if move["status"] != "planned":
            raise StateError(f"move #{move_id} is {move['status']}", code="bad_transition")
        element = _element_view(conn, int(move["element_id"]))
        starts, lands = MOVE_RULES[str(move["kind"])]
        if element["status"] not in starts:
            raise StateError(
                f"element {element['code']} is {element['status']};"
                f" the planned {move['kind']} no longer applies",
                code="bad_transition",
            )
        done_at = format_datetime(parse_datetime(completed_at, "completed_at"))
        if move["kind"] == "fit_up":
            gaps = signoff_gaps(conn, element, on=done_at[:10])
            if gaps:
                raise StateError(
                    f"element {element['code']} cannot go on stage: {'; '.join(gaps)}",
                    code="signoff_missing",
                )
        conn.execute(
            "UPDATE scenic_moves SET status = 'done', completed_at = ? WHERE id = ?",
            (done_at, move_id),
        )
        if lands:
            conn.execute(
                "UPDATE scenic_elements SET status = ? WHERE id = ?", (lands, element["id"])
            )
        if move["kind"] == "store":
            conn.execute(
                "UPDATE scenic_elements SET storage_location = ? WHERE id = ?",
                (move["to_location"], element["id"]),
            )
        audit.record(
            conn, actor, "scenic.move_complete", "scenic_move", move_id, {"kind": move["kind"]}
        )
    return _move_view(conn, move_id)


def cancel_move(conn: sqlite3.Connection, actor: str, move_id: int) -> dict[str, Any]:
    """Cancel a planned move."""
    with mutate(conn):
        move = _move_view(conn, move_id)
        if move["status"] != "planned":
            raise StateError(f"move #{move_id} is {move['status']}", code="bad_transition")
        conn.execute("UPDATE scenic_moves SET status = 'cancelled' WHERE id = ?", (move_id,))
        audit.record(conn, actor, "scenic.move_cancel", "scenic_move", move_id, {})
    return _move_view(conn, move_id)


def list_moves(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List moves in scheduled order."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("m.status = ?")
        params.append(_choice(status, MOVE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT m.id FROM scenic_moves m
          JOIN scenic_elements e ON e.id = m.element_id {where}
         ORDER BY m.scheduled_at, m.id
        """,
        params,
    ).fetchall()
    return [_move_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def production_report(
    conn: sqlite3.Connection, production_code: str, *, as_of: str
) -> dict[str, Any]:
    """Build state for one production: money, tasks, sign-off gaps."""
    production = productions.get_production(conn, production_code)
    day = _day(as_of, "as_of")
    elements = list_elements(conn, production_code=production_code)
    by_status: dict[str, int] = {}
    for element in elements:
        by_status[str(element["status"])] = by_status.get(str(element["status"]), 0) + 1
    live = [e for e in elements if e["status"] not in ("cancelled", "disposed")]
    unsigned = [
        {"element_code": e["code"], "kind": e["kind"], "gaps": signoff_gaps(conn, e, on=day)}
        for e in live
        if e["status"] in ("ready", "painting", "in_build")
    ]
    unsigned = [entry for entry in unsigned if entry["gaps"]]
    costs_by_kind = rows_list(
        conn.execute(
            """
            SELECT c.kind, COALESCE(SUM(c.amount_cents), 0) AS total_cents
              FROM scenic_costs c
              JOIN scenic_elements e ON e.id = c.element_id
             WHERE e.production_id = ?
             GROUP BY c.kind ORDER BY c.kind
            """,
            (production["id"],),
        ).fetchall()
    )
    return {
        "production_code": production["code"],
        "title": production["title"],
        "as_of": day,
        "elements": len(elements),
        "by_status": by_status,
        "estimated_cents": sum(int(e["estimated_cents"]) for e in live),
        "actual_cents": sum(int(e["actual_cents"]) for e in live),
        "variance_cents": sum(int(e["variance_cents"]) for e in live),
        "costs_by_kind": costs_by_kind,
        "tasks": sum(int(e["tasks"]) for e in live),
        "tasks_done": sum(int(e["tasks_done"]) for e in live),
        "overdue_tasks": list_tasks(conn, production_code=production_code, overdue_as_of=day),
        "unsigned": unsigned,
        "planned_moves": list_moves(conn, production_code=production_code, status="planned"),
        "element_list": elements,
    }


def workshop_report(conn: sqlite3.Connection, venue_code: str) -> dict[str, Any]:
    """Bench load and element queue for every workshop at a venue."""
    venue = venues.get_venue(conn, venue_code)
    workshops = []
    for workshop in list_workshops(conn, venue_code=venue_code):
        rows = conn.execute(
            "SELECT id FROM scenic_elements WHERE workshop_id = ?"
            " AND status IN ('designed', 'in_build', 'painting', 'ready')"
            " ORDER BY code",
            (workshop["id"],),
        ).fetchall()
        workshops.append(
            {
                **workshop,
                "elements": [_element_view(conn, int(row["id"])) for row in rows],
            }
        )
    return {"venue_code": venue["code"], "workshops": workshops}


def readiness(conn: sqlite3.Connection, production_code: str, *, on: str) -> dict[str, Any]:
    """Fit-up readiness: ready elements and what still blocks each."""
    production = productions.get_production(conn, production_code)
    day = _day(on, "on")
    entries = []
    for element in list_elements(conn, production_code=production_code):
        if element["status"] in ("cancelled", "disposed", "installed"):
            continue
        gaps = signoff_gaps(conn, element, on=day)
        entries.append(
            {
                "element_code": element["code"],
                "kind": element["kind"],
                "status": element["status"],
                "tasks": element["tasks"],
                "tasks_done": element["tasks_done"],
                "gaps": gaps,
                "fit_up_ready": element["status"] == "ready" and not gaps,
            }
        )
    return {
        "production_code": production["code"],
        "on": day,
        "elements": entries,
        "ready_count": sum(1 for entry in entries if entry["fit_up_ready"]),
        "blocked_count": sum(1 for entry in entries if not entry["fit_up_ready"]),
    }


def storage_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Where every stored or struck element currently sits."""
    rows = conn.execute(
        "SELECT id FROM scenic_elements WHERE status IN ('struck', 'stored')"
        " ORDER BY storage_location, code"
    ).fetchall()
    return [_element_view(conn, int(row["id"])) for row in rows]
