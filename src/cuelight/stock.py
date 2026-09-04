"""Props and costume stock: assignments, fittings, care and checkouts.

One stock register holds both props and costumes; costumes carry
measurements and a laundry cycle, props carry condition. The item
status is a state machine driven by real events, not free editing::

    available -> assigned -> checked_out -> assigned -> available
        |            |             |
        +-> laundry / maintenance <-+   (wear, damage, alteration)
        +-> lost / retired

Rules enforced here:

* An item has at most one active **assignment** (partial unique index)
  to a production, optionally for a role and/or a person. Returning a
  worn costume sends it to laundry; returning a damaged item sends it
  to maintenance with a repair ticket opened.
* **Fittings** are costume-only. Completing one compares the person's
  measurements with the costume's: more than 5cm over on any measure
  suggests ``too_small``, more than 8cm under suggests ``too_large``.
  ``alteration_needed`` sends the costume to maintenance with an
  alteration ticket at the quoted cost.
* **Care events** (laundry, repair, alteration, cleaning, inspection)
  are opened and closed explicitly; finishing laundry resets the wear
  counter. An item cannot be in care and checked out at once.
* **Checkouts** take an assigned item out for one performance of the
  production it is assigned to. Check-in counts a wear for costumes
  (laundry when the threshold is hit), charges 25% of replacement
  value for damage and the full value for loss, and closes the
  assignment when an item is lost.
"""

from __future__ import annotations

import sqlite3
from datetime import timedelta
from typing import Any

from cuelight import audit, boxoffice, people, productions
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import (
    apply_bp,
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

ITEM_KINDS = ("prop", "costume")
CONDITIONS = ("excellent", "good", "fair", "damaged")
ITEM_STATUSES = (
    "available",
    "assigned",
    "fitting",
    "laundry",
    "maintenance",
    "checked_out",
    "lost",
    "retired",
)
CARE_KINDS = ("laundry", "repair", "alteration", "cleaning", "inspection")
FIT_RESULTS = ("perfect", "alteration_needed", "too_small", "too_large")
DAMAGE_CHARGE_BP = 2500  # 25% of replacement value
MEASURES = ("chest_cm", "waist_cm", "hip_cm", "inseam_cm")


def _measure(value: int | None, field: str) -> int | None:
    if value is not None:
        bounded_int(value, field, minimum=0, maximum=300)
    return value


# ------------------------------------------------------------------- items


def get_item(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch a stock item by code, with its active assignment resolved."""
    row = conn.execute(
        "SELECT * FROM stock_items WHERE code = ?", (clean_code(code, "item code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"stock item {code} not found", code="item_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    assignment = conn.execute(
        "SELECT a.id, pr.code AS production_code, r.code AS role_code,"
        " p.code AS person_code, a.due_back_on FROM stock_assignments a"
        " JOIN productions pr ON pr.id = a.production_id"
        " LEFT JOIN roles r ON r.id = a.role_id"
        " LEFT JOIN people p ON p.id = a.person_id"
        " WHERE a.item_id = ? AND a.status = 'active'",
        (result["id"],),
    ).fetchone()
    result["assignment"] = row_dict(assignment)
    result["laundry_due"] = result["kind"] == "costume" and int(
        result["wears_since_laundry"]
    ) >= int(result["laundry_after_wears"])
    return result


def add_item(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    name: str,
    description: str = "",
    category: str = "",
    size_label: str = "",
    chest_cm: int | None = None,
    waist_cm: int | None = None,
    hip_cm: int | None = None,
    inseam_cm: int | None = None,
    condition: str = "good",
    replacement_value_cents: int = 0,
    location: str = "",
    laundry_after_wears: int = 3,
) -> dict[str, Any]:
    """Add a prop or costume to stock.

    Measurements belong to costumes; a prop with a chest measurement is
    a data-entry error worth refusing. Costumes need a size label or at
    least one measurement so fittings have something to compare.
    """
    _choice(kind, ITEM_KINDS, "kind")
    _choice(condition, CONDITIONS, "condition")
    bounded_int(replacement_value_cents, "replacement_value", minimum=0, maximum=100_000_000)
    bounded_int(laundry_after_wears, "laundry_after_wears", minimum=1, maximum=100)
    measures = {
        "chest_cm": _measure(chest_cm, "chest_cm"),
        "waist_cm": _measure(waist_cm, "waist_cm"),
        "hip_cm": _measure(hip_cm, "hip_cm"),
        "inseam_cm": _measure(inseam_cm, "inseam_cm"),
    }
    if kind == "prop" and any(value is not None for value in measures.values()):
        raise ValidationError("props do not carry body measurements", code="prop_measurements")
    if (
        kind == "costume"
        and not size_label.strip()
        and all(value is None for value in measures.values())
    ):
        raise ValidationError(
            "a costume needs a size label or at least one measurement",
            code="costume_unsized",
        )
    item_code = clean_code(code, "item code")
    with mutate(conn):
        if conn.execute("SELECT id FROM stock_items WHERE code = ?", (item_code,)).fetchone():
            raise ConflictError(f"stock item {item_code} already exists", code="item_exists")
        cursor = conn.execute(
            "INSERT INTO stock_items (code, kind, name, description, category,"
            " size_label, chest_cm, waist_cm, hip_cm, inseam_cm, condition,"
            " replacement_value_cents, location, laundry_after_wears)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                item_code,
                kind,
                clean_text(name, "name"),
                clean_text(description, "description", max_length=1000, allow_empty=True),
                clean_text(category, "category", max_length=80, allow_empty=True),
                clean_text(size_label, "size_label", max_length=40, allow_empty=True),
                measures["chest_cm"],
                measures["waist_cm"],
                measures["hip_cm"],
                measures["inseam_cm"],
                condition,
                replacement_value_cents,
                clean_text(location, "location", max_length=120, allow_empty=True),
                laundry_after_wears,
            ),
        )
        audit.record(
            conn,
            actor,
            "stock.add",
            "stock_item",
            int(cursor.lastrowid or 0),
            {"code": item_code, "kind": kind},
        )
    return get_item(conn, item_code)


def set_item_status(conn: sqlite3.Connection, actor: str, code: str, status: str) -> dict[str, Any]:
    """Manual status moves only: retire, un-retire, report found.

    Working states (assigned, checked out, laundry, maintenance) are
    reached through their own operations so the records stay honest.
    """
    _choice(status, ITEM_STATUSES, "status")
    with mutate(conn):
        item = get_item(conn, code)
        allowed: dict[str, tuple[str, ...]] = {
            "available": ("retired", "lost"),
            "retired": ("available",),
            "lost": ("available", "retired"),
        }
        if status not in allowed.get(str(item["status"]), ()):
            raise StateError(
                f"item {item['code']} is {item['status']}; it cannot be set to {status}"
                " directly (use assign/checkout/care operations)",
                code="bad_transition",
            )
        conn.execute("UPDATE stock_items SET status = ? WHERE id = ?", (status, item["id"]))
        audit.record(
            conn,
            actor,
            "stock.status",
            "stock_item",
            int(item["id"]),
            {"from": item["status"], "to": status},
        )
    return get_item(conn, code)


def list_items(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
    category: str | None = None,
) -> list[dict[str, Any]]:
    """List stock with assignment context, optionally filtered."""
    if kind is not None:
        _choice(kind, ITEM_KINDS, "kind")
    if status is not None:
        _choice(status, ITEM_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("i.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if category is not None:
        clauses.append("i.category = ?")
        params.append(category)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT i.*, pr.code AS assigned_production
          FROM stock_items i
          LEFT JOIN stock_assignments a
            ON a.item_id = i.id AND a.status = 'active'
          LEFT JOIN productions pr ON pr.id = a.production_id
          {where}
         ORDER BY i.kind, i.code
        """,
        params,
    ).fetchall()
    return rows_list(rows)


def _resting_status(conn: sqlite3.Connection, item_id: int) -> str:
    """Where an item lands when care/fitting finishes."""
    active = conn.execute(
        "SELECT id FROM stock_assignments WHERE item_id = ? AND status = 'active'",
        (item_id,),
    ).fetchone()
    return "assigned" if active is not None else "available"


def _open_care(
    conn: sqlite3.Connection,
    *,
    item_id: int,
    kind: str,
    started_on: str,
    cost_cents: int = 0,
    notes: str = "",
) -> int:
    cursor = conn.execute(
        "INSERT INTO care_events (item_id, kind, started_on, cost_cents, notes)"
        " VALUES (?, ?, ?, ?, ?)",
        (item_id, kind, started_on, cost_cents, notes),
    )
    return int(cursor.lastrowid or 0)


# -------------------------------------------------------------- assignments


def assign_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    production_code: str,
    role_code: str | None = None,
    person_code: str | None = None,
    assigned_on: str,
    due_back_on: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Assign an available item to a production (role/person optional).

    A costume assigned to a person should have been fitted to them:
    if the person has a completed fitting for this costume whose
    result was too small/large, the assignment is refused until an
    alteration or a better fit is recorded.
    """
    with mutate(conn):
        item = get_item(conn, code)
        if item["status"] != "available":
            raise StateError(
                f"item {item['code']} is {item['status']}, not available", code="item_unavailable"
            )
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        role_id: int | None = None
        if role_code is not None:
            role = productions.get_role(conn, production_code, role_code)
            if role["status"] == "cut":
                raise StateError(f"role {role['code']} has been cut", code="role_cut")
            role_id = int(role["id"])
        person_id: int | None = None
        if person_code is not None:
            person = people.get_person(conn, person_code)
            if person["status"] != "active":
                raise StateError(f"person {person['code']} is inactive", code="person_inactive")
            person_id = int(person["id"])
        assigned = parse_date(assigned_on, "assigned_on")
        due = parse_date(due_back_on, "due_back_on") if due_back_on else None
        if due is not None and due < assigned:
            raise ValidationError("due_back_on is before assigned_on", code="bad_date_range")
        if person_id is not None and item["kind"] == "costume":
            fitting = conn.execute(
                "SELECT fit_result FROM fittings WHERE item_id = ? AND person_id = ?"
                " AND status = 'completed' ORDER BY id DESC LIMIT 1",
                (item["id"], person_id),
            ).fetchone()
            if fitting is not None and fitting["fit_result"] in ("too_small", "too_large"):
                raise StateError(
                    f"the last fitting of {item['code']} for {person_code} was"
                    f" {fitting['fit_result']}; alter it or pick another costume",
                    code="costume_does_not_fit",
                )
        cursor = conn.execute(
            "INSERT INTO stock_assignments (item_id, production_id, role_id,"
            " person_id, assigned_on, due_back_on, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                production["id"],
                role_id,
                person_id,
                assigned.isoformat(),
                due.isoformat() if due else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        assignment_id = int(cursor.lastrowid or 0)
        conn.execute("UPDATE stock_items SET status = 'assigned' WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            "stock.assign",
            "stock_item",
            int(item["id"]),
            {"production": production["code"], "assignment": assignment_id},
        )
    return _assignment_view(conn, assignment_id)


def _assignment_view(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, i.code AS item_code, i.kind AS item_kind,
               pr.code AS production_code, r.code AS role_code,
               p.code AS person_code
          FROM stock_assignments a
          JOIN stock_items i ON i.id = a.item_id
          JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN roles r ON r.id = a.role_id
          LEFT JOIN people p ON p.id = a.person_id
         WHERE a.id = ?
        """,
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"assignment #{assignment_id} not found", code="assignment_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def return_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    returned_on: str,
    condition: str | None = None,
) -> dict[str, Any]:
    """Return an assigned item; worn costumes go to laundry, damaged
    items to maintenance with a repair ticket."""
    if condition is not None:
        _choice(condition, CONDITIONS, "condition")
    with mutate(conn):
        item = get_item(conn, code)
        if item["status"] == "checked_out":
            raise StateError(
                f"item {item['code']} is checked out; check it in first", code="item_checked_out"
            )
        if item["assignment"] is None:
            raise StateError(f"item {item['code']} has no active assignment", code="not_assigned")
        returned = parse_date(returned_on, "returned_on")
        assignment_id = int(item["assignment"]["id"])
        final_condition = condition or str(item["condition"])
        conn.execute(
            "UPDATE stock_assignments SET status = 'returned', returned_on = ? WHERE id = ?",
            (returned.isoformat(), assignment_id),
        )
        if final_condition == "damaged":
            new_status = "maintenance"
            _open_care(
                conn,
                item_id=int(item["id"]),
                kind="repair",
                started_on=returned.isoformat(),
                notes="damaged on return from assignment",
            )
        elif item["kind"] == "costume" and int(item["wears_since_laundry"]) > 0:
            new_status = "laundry"
            _open_care(
                conn,
                item_id=int(item["id"]),
                kind="laundry",
                started_on=returned.isoformat(),
                notes="worn during assignment",
            )
        else:
            new_status = "available"
        conn.execute(
            "UPDATE stock_items SET status = ?, condition = ? WHERE id = ?",
            (new_status, final_condition, item["id"]),
        )
        audit.record(
            conn,
            actor,
            "stock.return",
            "stock_item",
            int(item["id"]),
            {"assignment": assignment_id, "to_status": new_status},
        )
    result = _assignment_view(conn, assignment_id)
    result["item_status"] = new_status
    return result


def list_assignments(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    active_only: bool = True,
) -> list[dict[str, Any]]:
    """List assignments, optionally for one production."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("a.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if active_only:
        clauses.append("a.status = 'active'")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT a.*, i.code AS item_code, i.kind AS item_kind,
               pr.code AS production_code, r.code AS role_code,
               p.code AS person_code
          FROM stock_assignments a
          JOIN stock_items i ON i.id = a.item_id
          JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN roles r ON r.id = a.role_id
          LEFT JOIN people p ON p.id = a.person_id
          {where}
         ORDER BY a.assigned_on, a.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# ----------------------------------------------------------------- fittings


def assess_fit(
    costume: dict[str, Any],
    *,
    chest_cm: int | None = None,
    waist_cm: int | None = None,
    hip_cm: int | None = None,
) -> dict[str, Any]:
    """Compare person measurements with a costume's, measure by measure.

    A person more than 5cm over the costume on any shared measure
    suggests ``too_small``; more than 8cm under on every shared measure
    suggests ``too_large``; anything else is ``perfect``. With no
    shared measures the suggestion is ``None`` (nothing to compare).
    """
    person = {"chest_cm": chest_cm, "waist_cm": waist_cm, "hip_cm": hip_cm}
    deltas: dict[str, int] = {}
    for measure, value in person.items():
        costume_value = costume.get(measure)
        if value is not None and costume_value is not None:
            deltas[measure] = value - int(costume_value)
    if not deltas:
        return {"deltas": deltas, "suggested": None}
    if any(delta > 5 for delta in deltas.values()):
        suggested = "too_small"
    elif all(delta < -8 for delta in deltas.values()):
        suggested = "too_large"
    else:
        suggested = "perfect"
    return {"deltas": deltas, "suggested": suggested}


def schedule_fitting(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    person_code: str,
    scheduled_at: str,
    production_code: str | None = None,
) -> dict[str, Any]:
    """Book a one-hour fitting; item and person cannot double-book."""
    with mutate(conn):
        item = get_item(conn, code)
        if item["kind"] != "costume":
            raise ValidationError(
                f"item {item['code']} is a prop; fittings are for costumes", code="not_a_costume"
            )
        if item["status"] not in ("available", "assigned", "fitting"):
            raise StateError(
                f"item {item['code']} is {item['status']} and cannot be fitted",
                code="item_unavailable",
            )
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is inactive", code="person_inactive")
        production_id: int | None = None
        if production_code is not None:
            production_id = int(productions.get_production(conn, production_code)["id"])
        start = parse_datetime(scheduled_at, "scheduled_at")

        end = start + timedelta(minutes=60)
        clash = conn.execute(
            "SELECT f.id, i.code AS item_code, p.code AS person_code FROM fittings f"
            " JOIN stock_items i ON i.id = f.item_id"
            " JOIN people p ON p.id = f.person_id"
            " WHERE f.status = 'scheduled' AND (f.item_id = ? OR f.person_id = ?)"
            " AND f.scheduled_at < ? AND f.scheduled_at > ?"
            " ORDER BY f.scheduled_at LIMIT 1",
            (
                item["id"],
                person["id"],
                format_datetime(end),
                format_datetime(start - timedelta(minutes=60)),
            ),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"fitting #{clash['id']} ({clash['item_code']} for {clash['person_code']})"
                " overlaps that hour",
                code="fitting_double_booked",
            )
        cursor = conn.execute(
            "INSERT INTO fittings (item_id, person_id, production_id, scheduled_at)"
            " VALUES (?, ?, ?, ?)",
            (item["id"], person["id"], production_id, format_datetime(start)),
        )
        fitting_id = int(cursor.lastrowid or 0)
        if item["status"] == "available":
            conn.execute("UPDATE stock_items SET status = 'fitting' WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            "fitting.schedule",
            "stock_item",
            int(item["id"]),
            {"fitting": fitting_id, "person": person["code"]},
        )
    return _fitting_view(conn, fitting_id)


def _fitting_view(conn: sqlite3.Connection, fitting_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.*, i.code AS item_code, p.code AS person_code,
               p.name AS person_name, pr.code AS production_code
          FROM fittings f
          JOIN stock_items i ON i.id = f.item_id
          JOIN people p ON p.id = f.person_id
          LEFT JOIN productions pr ON pr.id = f.production_id
         WHERE f.id = ?
        """,
        (fitting_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"fitting #{fitting_id} not found", code="fitting_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def complete_fitting(
    conn: sqlite3.Connection,
    actor: str,
    fitting_id: int,
    *,
    chest_cm: int | None = None,
    waist_cm: int | None = None,
    hip_cm: int | None = None,
    fit_result: str | None = None,
    alteration_notes: str = "",
    alteration_cost_cents: int = 0,
    completed_at: str | None = None,
) -> dict[str, Any]:
    """Complete a fitting, defaulting the result to the measurement fit.

    ``alteration_needed`` opens an alteration care ticket at the quoted
    cost and parks the costume in maintenance; other results return it
    to its resting status.
    """
    if fit_result is not None:
        _choice(fit_result, FIT_RESULTS, "fit_result")
    bounded_int(alteration_cost_cents, "alteration_cost", minimum=0, maximum=100_000_000)
    with mutate(conn):
        fitting = _fitting_view(conn, fitting_id)
        if fitting["status"] != "scheduled":
            raise StateError(f"fitting #{fitting_id} is {fitting['status']}", code="fitting_final")
        item = get_item(conn, str(fitting["item_code"]))
        assessment = assess_fit(
            item,
            chest_cm=_measure(chest_cm, "chest_cm"),
            waist_cm=_measure(waist_cm, "waist_cm"),
            hip_cm=_measure(hip_cm, "hip_cm"),
        )
        result_fit = fit_result or assessment["suggested"]
        if result_fit is None:
            raise ValidationError(
                "give measurements that overlap the costume's, or an explicit fit result",
                code="fit_unknown",
            )
        completed = (
            format_datetime(parse_datetime(completed_at, "completed_at"))
            if completed_at
            else str(fitting["scheduled_at"])
        )
        conn.execute(
            "UPDATE fittings SET status = 'completed', chest_cm = ?, waist_cm = ?,"
            " hip_cm = ?, fit_result = ?, alteration_notes = ?,"
            " alteration_cost_cents = ?, completed_at = ? WHERE id = ?",
            (
                chest_cm,
                waist_cm,
                hip_cm,
                result_fit,
                clean_text(alteration_notes, "alteration_notes", max_length=1000, allow_empty=True),
                alteration_cost_cents,
                completed,
                fitting_id,
            ),
        )
        if result_fit == "alteration_needed":
            _open_care(
                conn,
                item_id=int(item["id"]),
                kind="alteration",
                started_on=completed[:10],
                cost_cents=alteration_cost_cents,
                notes=alteration_notes or f"from fitting #{fitting_id}",
            )
            conn.execute(
                "UPDATE stock_items SET status = 'maintenance' WHERE id = ?", (item["id"],)
            )
        elif item["status"] == "fitting":
            conn.execute(
                "UPDATE stock_items SET status = ? WHERE id = ?",
                (_resting_status(conn, int(item["id"])), item["id"]),
            )
        audit.record(
            conn,
            actor,
            "fitting.complete",
            "stock_item",
            int(item["id"]),
            {"fitting": fitting_id, "fit_result": result_fit},
        )
    result = _fitting_view(conn, fitting_id)
    result["assessment"] = assessment
    return result


def set_fitting_status(
    conn: sqlite3.Connection, actor: str, fitting_id: int, status: str
) -> dict[str, Any]:
    """Cancel a fitting or mark a no-show, freeing the costume."""
    _choice(status, ("cancelled", "no_show"), "status")
    with mutate(conn):
        fitting = _fitting_view(conn, fitting_id)
        if fitting["status"] != "scheduled":
            raise StateError(f"fitting #{fitting_id} is {fitting['status']}", code="fitting_final")
        item = get_item(conn, str(fitting["item_code"]))
        conn.execute("UPDATE fittings SET status = ? WHERE id = ?", (status, fitting_id))
        if item["status"] == "fitting":
            conn.execute(
                "UPDATE stock_items SET status = ? WHERE id = ?",
                (_resting_status(conn, int(item["id"])), item["id"]),
            )
        audit.record(
            conn,
            actor,
            "fitting.status",
            "stock_item",
            int(item["id"]),
            {"fitting": fitting_id, "to": status},
        )
    return _fitting_view(conn, fitting_id)


def list_fittings(
    conn: sqlite3.Connection,
    *,
    item_code: str | None = None,
    person_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List fittings, optionally by item, person or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if item_code is not None:
        clauses.append("f.item_id = ?")
        params.append(get_item(conn, item_code)["id"])
    if person_code is not None:
        clauses.append("f.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if status is not None:
        _choice(status, ("scheduled", "completed", "cancelled", "no_show"), "status")
        clauses.append("f.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT f.*, i.code AS item_code, p.code AS person_code,
               pr.code AS production_code
          FROM fittings f
          JOIN stock_items i ON i.id = f.item_id
          JOIN people p ON p.id = f.person_id
          LEFT JOIN productions pr ON pr.id = f.production_id
          {where}
         ORDER BY f.scheduled_at, f.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# --------------------------------------------------------------------- care


def start_care(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    started_on: str,
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Send an item to laundry/repair/alteration/cleaning/inspection."""
    _choice(kind, CARE_KINDS, "kind")
    bounded_int(cost_cents, "cost", minimum=0, maximum=100_000_000)
    with mutate(conn):
        item = get_item(conn, code)
        if kind == "laundry" and item["kind"] != "costume":
            raise ValidationError("props are cleaned, not laundered", code="prop_laundry")
        if item["status"] not in ("available", "assigned", "fitting"):
            raise StateError(
                f"item {item['code']} is {item['status']} and cannot go into care",
                code="item_unavailable",
            )
        started = parse_date(started_on, "started_on")
        new_status = "laundry" if kind == "laundry" else "maintenance"
        open_care = conn.execute(
            "SELECT id FROM care_events WHERE item_id = ? AND status = 'open'",
            (item["id"],),
        ).fetchone()
        if open_care is not None:
            raise ConflictError(
                f"item {item['code']} already has open care event #{open_care['id']}",
                code="care_already_open",
            )
        care_id = _open_care(
            conn,
            item_id=int(item["id"]),
            kind=kind,
            started_on=started.isoformat(),
            cost_cents=cost_cents,
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
        conn.execute("UPDATE stock_items SET status = ? WHERE id = ?", (new_status, item["id"]))
        audit.record(
            conn,
            actor,
            "stock.care_start",
            "stock_item",
            int(item["id"]),
            {"care": care_id, "kind": kind},
        )
    return _care_view(conn, care_id)


def _care_view(conn: sqlite3.Connection, care_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, i.code AS item_code FROM care_events c"
        " JOIN stock_items i ON i.id = c.item_id WHERE c.id = ?",
        (care_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"care event #{care_id} not found", code="care_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def finish_care(
    conn: sqlite3.Connection,
    actor: str,
    care_id: int,
    *,
    finished_on: str,
    cost_cents: int | None = None,
    condition_after: str | None = None,
    cancel: bool = False,
) -> dict[str, Any]:
    """Close a care event, returning the item to its resting status.

    Finishing laundry resets the wear counter and stamps the date;
    finishing a repair/alteration can record the improved condition.
    """
    if condition_after is not None:
        _choice(condition_after, CONDITIONS, "condition_after")
    if cost_cents is not None:
        bounded_int(cost_cents, "cost", minimum=0, maximum=100_000_000)
    with mutate(conn):
        care = _care_view(conn, care_id)
        if care["status"] != "open":
            raise StateError(f"care event #{care_id} is {care['status']}", code="care_final")
        finished = parse_date(finished_on, "finished_on")
        if finished.isoformat() < str(care["started_on"]):
            raise ValidationError("finished_on is before started_on", code="bad_date_range")
        item = get_item(conn, str(care["item_code"]))
        conn.execute(
            "UPDATE care_events SET status = ?, finished_on = ?,"
            " cost_cents = COALESCE(?, cost_cents), condition_after = ? WHERE id = ?",
            (
                "cancelled" if cancel else "done",
                finished.isoformat(),
                cost_cents,
                condition_after,
                care_id,
            ),
        )
        resting = _resting_status(conn, int(item["id"]))
        if not cancel and care["kind"] == "laundry":
            conn.execute(
                "UPDATE stock_items SET status = ?, wears_since_laundry = 0,"
                " last_laundered_on = ? WHERE id = ?",
                (resting, finished.isoformat(), item["id"]),
            )
        elif condition_after is not None and not cancel:
            conn.execute(
                "UPDATE stock_items SET status = ?, condition = ? WHERE id = ?",
                (resting, condition_after, item["id"]),
            )
        else:
            conn.execute("UPDATE stock_items SET status = ? WHERE id = ?", (resting, item["id"]))
        audit.record(
            conn,
            actor,
            "stock.care_finish",
            "stock_item",
            int(item["id"]),
            {"care": care_id, "cancelled": cancel},
        )
    return _care_view(conn, care_id)


def list_care(
    conn: sqlite3.Connection, *, item_code: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List care events, optionally for one item / status."""
    clauses: list[str] = []
    params: list[Any] = []
    if item_code is not None:
        clauses.append("c.item_id = ?")
        params.append(get_item(conn, item_code)["id"])
    if status is not None:
        _choice(status, ("open", "done", "cancelled"), "status")
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.*, i.code AS item_code FROM care_events c
        JOIN stock_items i ON i.id = c.item_id {where}
        ORDER BY c.started_on, c.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# ---------------------------------------------------------------- checkouts


def checkout_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    performance_id: int,
    person_code: str | None = None,
    checked_out_at: str,
    due_back_at: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Take an assigned item out for one performance of its production."""
    with mutate(conn):
        item = get_item(conn, code)
        if item["status"] != "assigned" or item["assignment"] is None:
            raise StateError(
                f"item {item['code']} is {item['status']}; only assigned items check out",
                code="item_unavailable",
            )
        performance = boxoffice.get_performance(conn, performance_id)
        if performance["status"] in ("cancelled", "performed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_final",
            )
        if item["assignment"]["production_code"] != performance["production_code"]:
            raise ConflictError(
                f"item {item['code']} is assigned to {item['assignment']['production_code']},"
                f" not {performance['production_code']}",
                code="wrong_production",
            )
        person_id: int | None = None
        if person_code is not None:
            person_id = int(people.get_person(conn, person_code)["id"])
        out_at = parse_datetime(checked_out_at, "checked_out_at")
        due = (
            parse_datetime(due_back_at, "due_back_at")
            if due_back_at
            else parse_datetime(str(performance["ends_at"]))
        )
        if due < out_at:
            raise ValidationError("due_back_at is before checked_out_at", code="bad_date_range")
        cursor = conn.execute(
            "INSERT INTO stock_checkouts (item_id, performance_id, person_id,"
            " checked_out_at, due_back_at, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                item["id"],
                performance_id,
                person_id,
                format_datetime(out_at),
                format_datetime(due),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        checkout_id = int(cursor.lastrowid or 0)
        conn.execute("UPDATE stock_items SET status = 'checked_out' WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            "stock.checkout",
            "stock_item",
            int(item["id"]),
            {"checkout": checkout_id, "performance": performance_id},
        )
    return _checkout_view(conn, checkout_id)


def _checkout_view(conn: sqlite3.Connection, checkout_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, i.code AS item_code, i.kind AS item_kind,
               pr.code AS production_code, p.code AS person_code
          FROM stock_checkouts c
          JOIN stock_items i ON i.id = c.item_id
          JOIN performances pf ON pf.id = c.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN people p ON p.id = c.person_id
         WHERE c.id = ?
        """,
        (checkout_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"checkout #{checkout_id} not found", code="checkout_not_found")
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


def checkin_item(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    returned_at: str,
    condition: str = "good",
    charge_cents: int | None = None,
) -> dict[str, Any]:
    """Check an item back in, charging damage/loss and counting wears.

    Damage charges 25% of replacement value and opens a repair ticket;
    loss charges the full value, marks the item lost and closes its
    assignment. A costume hitting its wear threshold goes to laundry.
    ``charge_cents`` overrides the computed charge (manager decision).
    """
    _choice(condition, (*CONDITIONS, "lost"), "condition")
    if charge_cents is not None:
        bounded_int(charge_cents, "charge", minimum=0, maximum=100_000_000)
    with mutate(conn):
        item = get_item(conn, code)
        row = conn.execute(
            "SELECT * FROM stock_checkouts WHERE item_id = ? AND status = 'out'",
            (item["id"],),
        ).fetchone()
        if row is None:
            raise StateError(f"item {item['code']} is not checked out", code="not_checked_out")
        checkout = row_dict(row)
        checkout = require_not_none(checkout, "checkout")
        returned = parse_datetime(returned_at, "returned_at")
        if format_datetime(returned) < str(checkout["checked_out_at"]):
            raise ValidationError("returned_at is before checked_out_at", code="bad_date_range")
        replacement = int(item["replacement_value_cents"])
        if charge_cents is not None:
            charge = charge_cents
        elif condition == "lost":
            charge = replacement
        elif condition == "damaged":
            charge = apply_bp(replacement, DAMAGE_CHARGE_BP)
        else:
            charge = 0
        wears = int(item["wears_since_laundry"]) + (1 if item["kind"] == "costume" else 0)
        conn.execute(
            "UPDATE stock_checkouts SET status = ?, returned_at = ?,"
            " condition_on_return = ?, charge_cents = ? WHERE id = ?",
            (
                "lost" if condition == "lost" else "returned",
                format_datetime(returned),
                condition,
                charge,
                checkout["id"],
            ),
        )
        if condition == "lost":
            new_status = "lost"
            conn.execute(
                "UPDATE stock_assignments SET status = 'returned', returned_on = ?"
                " WHERE item_id = ? AND status = 'active'",
                (format_datetime(returned)[:10], item["id"]),
            )
            conn.execute(
                "UPDATE stock_items SET status = 'lost', wears_since_laundry = ?" " WHERE id = ?",
                (wears, item["id"]),
            )
        elif condition == "damaged":
            new_status = "maintenance"
            _open_care(
                conn,
                item_id=int(item["id"]),
                kind="repair",
                started_on=format_datetime(returned)[:10],
                notes=f"damaged at performance checkout #{checkout['id']}",
            )
            conn.execute(
                "UPDATE stock_items SET status = 'maintenance', condition = 'damaged',"
                " wears_since_laundry = ? WHERE id = ?",
                (wears, item["id"]),
            )
        elif item["kind"] == "costume" and wears >= int(item["laundry_after_wears"]):
            new_status = "laundry"
            _open_care(
                conn,
                item_id=int(item["id"]),
                kind="laundry",
                started_on=format_datetime(returned)[:10],
                notes=f"{wears} wears since laundry",
            )
            conn.execute(
                "UPDATE stock_items SET status = 'laundry', condition = ?,"
                " wears_since_laundry = ? WHERE id = ?",
                (condition, wears, item["id"]),
            )
        else:
            new_status = _resting_status(conn, int(item["id"]))
            conn.execute(
                "UPDATE stock_items SET status = ?, condition = ?,"
                " wears_since_laundry = ? WHERE id = ?",
                (new_status, condition, wears, item["id"]),
            )
        audit.record(
            conn,
            actor,
            "stock.checkin",
            "stock_item",
            int(item["id"]),
            {
                "checkout": checkout["id"],
                "condition": condition,
                "charge_cents": charge,
                "to_status": new_status,
            },
        )
    result = _checkout_view(conn, int(checkout["id"]))
    result["item_status"] = new_status
    return result


def list_checkouts(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List checkouts, optionally for one performance / status."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        boxoffice.get_performance(conn, performance_id)
        clauses.append("c.performance_id = ?")
        params.append(performance_id)
    if status is not None:
        _choice(status, ("out", "returned", "lost"), "status")
        clauses.append("c.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.*, i.code AS item_code, pr.code AS production_code,
               p.code AS person_code
          FROM stock_checkouts c
          JOIN stock_items i ON i.id = c.item_id
          JOIN performances pf ON pf.id = c.performance_id
          JOIN productions pr ON pr.id = pf.production_id
          LEFT JOIN people p ON p.id = c.person_id
          {where}
         ORDER BY c.checked_out_at, c.id
        """,
        params,
    ).fetchall()
    return rows_list(rows)


# ------------------------------------------------------------------ reports


def overdue_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Assignments and checkouts past due, plus laundry-due costumes."""
    moment = parse_datetime(as_of, "as_of")
    day = moment.date().isoformat()
    assignments = rows_list(
        conn.execute(
            """
            SELECT a.id, i.code AS item_code, pr.code AS production_code,
                   a.due_back_on
              FROM stock_assignments a
              JOIN stock_items i ON i.id = a.item_id
              JOIN productions pr ON pr.id = a.production_id
             WHERE a.status = 'active' AND a.due_back_on IS NOT NULL
               AND a.due_back_on < ?
             ORDER BY a.due_back_on
            """,
            (day,),
        ).fetchall()
    )
    checkouts = rows_list(
        conn.execute(
            """
            SELECT c.id, i.code AS item_code, c.performance_id, c.due_back_at
              FROM stock_checkouts c JOIN stock_items i ON i.id = c.item_id
             WHERE c.status = 'out' AND c.due_back_at < ?
             ORDER BY c.due_back_at
            """,
            (format_datetime(moment),),
        ).fetchall()
    )
    laundry = rows_list(
        conn.execute(
            "SELECT code, wears_since_laundry, laundry_after_wears, status"
            " FROM stock_items WHERE kind = 'costume'"
            " AND wears_since_laundry >= laundry_after_wears"
            " AND status NOT IN ('laundry', 'lost', 'retired') ORDER BY code"
        ).fetchall()
    )
    return {
        "as_of": format_datetime(moment),
        "overdue_assignments": assignments,
        "overdue_checkouts": checkouts,
        "laundry_due": laundry,
    }


def stock_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Counts by kind/status/condition and total replacement value."""
    rows = rows_list(
        conn.execute(
            "SELECT kind, status, condition, COUNT(*) AS n,"
            " SUM(replacement_value_cents) AS value_cents"
            " FROM stock_items GROUP BY kind, status, condition"
        ).fetchall()
    )
    by_status: dict[str, int] = {}
    by_kind: dict[str, int] = {}
    total = 0
    value = 0
    for row in rows:
        by_status[str(row["status"])] = by_status.get(str(row["status"]), 0) + int(row["n"])
        by_kind[str(row["kind"])] = by_kind.get(str(row["kind"]), 0) + int(row["n"])
        total += int(row["n"])
        value += int(row["value_cents"] or 0)
    open_care = conn.execute(
        "SELECT COUNT(*) AS n FROM care_events WHERE status = 'open'"
    ).fetchone()["n"]
    return {
        "items": total,
        "by_kind": by_kind,
        "by_status": by_status,
        "replacement_value_cents": value,
        "open_care_events": int(open_care),
    }


def charges_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Damage/loss charges and care costs charged to one production."""
    production = productions.get_production(conn, production_code)
    charges = rows_list(
        conn.execute(
            """
            SELECT c.id AS checkout_id, i.code AS item_code,
                   c.condition_on_return, c.charge_cents, c.returned_at
              FROM stock_checkouts c
              JOIN stock_items i ON i.id = c.item_id
              JOIN performances pf ON pf.id = c.performance_id
             WHERE pf.production_id = ? AND c.charge_cents > 0
             ORDER BY c.id
            """,
            (production["id"],),
        ).fetchall()
    )
    care = rows_list(
        conn.execute(
            """
            SELECT ce.id AS care_id, i.code AS item_code, ce.kind,
                   ce.cost_cents, ce.status
              FROM care_events ce
              JOIN stock_items i ON i.id = ce.item_id
              JOIN stock_assignments a
                ON a.item_id = i.id AND a.production_id = ?
             WHERE ce.cost_cents > 0
             GROUP BY ce.id
             ORDER BY ce.id
            """,
            (production["id"],),
        ).fetchall()
    )
    return {
        "production_code": production["code"],
        "damage_charges": charges,
        "damage_total_cents": sum(int(c["charge_cents"]) for c in charges),
        "care_costs": care,
        "care_total_cents": sum(int(c["cost_cents"]) for c in care),
    }
