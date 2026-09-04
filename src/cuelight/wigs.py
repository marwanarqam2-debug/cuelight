"""Wig, hair and makeup department operations.

Three linked workflows live here because they share a room, a call
sheet and a hygiene regime.

**Pieces** are individual wigs, hairpieces, facial hair and
prosthetics. Each carries its base material, colour, lace type,
purchase price and weekly hire fee (integer USD cents), a lifespan
counted in uses and a cleaning interval counted in uses since the
last clean. A piece moves ``in_stock -> fitting -> assigned ->
in_use`` and back through ``cleaning`` or ``repair``; retirement is
refused while an assignment is live, and a piece whose uses have
reached its lifespan cannot be assigned again until it is retired or
its lifespan is honestly extended by a repair.

**Assignments** bind a piece to a person on a production for a date
range. The piece cannot be double-booked, one performer cannot wear
two pieces for the same production at once, a fitting (with head
measurement) must be recorded before the assignment goes active, and
activation is refused when the piece is due a clean. Returning a
piece counts the uses, sends it to cleaning when the interval is
reached, and charges the hire fee by started weeks.

**Makeup designs** are per production/person/role looks with
application and removal minutes and allergen notes; approval is a
separation-of-duties step the designer cannot perform. **Makeup
stock** is consumable units with expiry dates and reorder levels;
issuing expired stock is refused, stock that requires a patch test
can only be issued to a person with a current passing patch test for
that product, and every movement (restock, issue, return, waste) is
ledgered so the shelf count is always explainable. **Care jobs**
(clean, restyle, repair) are scheduled against pieces with a vendor
and cost; completing a clean resets the uses-since-clean counter.

Reports: production readiness (unfitted assignments, unapproved
designs, pieces due a clean), hygiene (overdue cleans, expired and
low stock, patch tests expiring), and money (purchase value, hire
fees charged, care costs, makeup issued at cost).
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

PIECE_KINDS = ("wig", "hairpiece", "facial_hair", "prosthetic")
BASE_MATERIALS = ("human_hair", "synthetic", "blend", "foam_latex", "silicone")
PIECE_STATUSES = (
    "in_stock",
    "fitting",
    "assigned",
    "in_use",
    "cleaning",
    "repair",
    "retired",
)
ASSIGNMENT_STATUSES = ("reserved", "fitted", "active", "returned", "cancelled")
LIVE_ASSIGNMENT_STATUSES = ("reserved", "fitted", "active")
DESIGN_STATUSES = ("draft", "approved", "archived")
STOCK_CATEGORIES = (
    "foundation",
    "powder",
    "paint",
    "adhesive",
    "remover",
    "prosthetic_supply",
    "hair_product",
    "tool",
    "other",
)
MOVEMENT_KINDS = ("restock", "issue", "return", "waste")
PATCH_RESULTS = ("pass", "fail")
CARE_KINDS = ("clean", "restyle", "repair")
CARE_STATUSES = ("scheduled", "done", "cancelled")
PATCH_TEST_VALID_DAYS = 180


def _piece_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, p.code AS production_code FROM wig_pieces w"
        " LEFT JOIN productions p ON p.id = w.production_id WHERE w.code = ?",
        (clean_code(code, "piece code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"wig piece {code} not found", code="piece_not_found")
    return dict(row)


def _piece_view(row: dict[str, Any]) -> dict[str, Any]:
    view = dict(row)
    view["uses_remaining"] = max(0, int(row["lifespan_uses"]) - int(row["uses_count"]))
    view["clean_due"] = int(row["uses_since_clean"]) >= int(row["cleaning_interval_uses"])
    return view


def add_piece(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    name: str,
    base_material: str,
    colour: str = "",
    lace_type: str = "",
    production_code: str = "",
    purchase_cents: int = 0,
    hire_fee_cents_per_week: int = 0,
    acquired_on: str,
    lifespan_uses: int = 100,
    cleaning_interval_uses: int = 8,
) -> dict[str, Any]:
    """Register a wig/hair/prosthetic piece into stock."""
    _choice(kind, PIECE_KINDS, "kind")
    _choice(base_material, BASE_MATERIALS, "base_material")
    piece_code = clean_code(code, "piece code")
    bounded_int(purchase_cents, "purchase_cents", minimum=0, maximum=100_000_000)
    bounded_int(hire_fee_cents_per_week, "hire_fee_cents_per_week", minimum=0, maximum=10_000_000)
    bounded_int(lifespan_uses, "lifespan_uses", minimum=1, maximum=100_000)
    bounded_int(cleaning_interval_uses, "cleaning_interval_uses", minimum=1, maximum=1000)
    if cleaning_interval_uses > lifespan_uses:
        raise ValidationError(
            "cleaning interval cannot exceed the piece lifespan",
            code="cleaning_interval_too_long",
        )
    acquired = parse_date(acquired_on, "acquired_on").isoformat()
    with mutate(conn):
        production = productions.get_production(conn, production_code) if production_code else None
        if conn.execute("SELECT id FROM wig_pieces WHERE code = ?", (piece_code,)).fetchone():
            raise ConflictError(f"piece {piece_code} already exists", code="piece_exists")
        cursor = conn.execute(
            "INSERT INTO wig_pieces (code, kind, name, base_material, colour, lace_type,"
            " production_id, purchase_cents, hire_fee_cents_per_week, acquired_on,"
            " lifespan_uses, cleaning_interval_uses, last_cleaned_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                piece_code,
                kind,
                clean_text(name, "name"),
                base_material,
                clean_text(colour, "colour", max_length=80, allow_empty=True),
                clean_text(lace_type, "lace_type", max_length=80, allow_empty=True),
                production["id"] if production else None,
                purchase_cents,
                hire_fee_cents_per_week,
                acquired,
                lifespan_uses,
                cleaning_interval_uses,
                acquired,
            ),
        )
        audit.record(
            conn,
            actor,
            "wigs.piece_add",
            "wig_piece",
            int(cursor.lastrowid or 0),
            {"code": piece_code, "kind": kind},
        )
    return get_piece(conn, piece_code)


def get_piece(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One piece with derived wear and hygiene flags."""
    return _piece_view(_piece_row(conn, code))


def list_pieces(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    kind: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """Pieces, optionally filtered."""
    if status is not None:
        _choice(status, PIECE_STATUSES, "status")
    if kind is not None:
        _choice(kind, PIECE_KINDS, "kind")
    rows = conn.execute(
        "SELECT w.*, p.code AS production_code FROM wig_pieces w"
        " LEFT JOIN productions p ON p.id = w.production_id ORDER BY w.code"
    ).fetchall()
    views = [_piece_view(row) for row in rows_list(rows)]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    if kind is not None:
        views = [v for v in views if v["kind"] == kind]
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        views = [v for v in views if v["production_code"] == wanted]
    return views


def set_piece_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a piece to cleaning/repair/stock/retired with guards."""
    _choice(status, PIECE_STATUSES, "status")
    with mutate(conn):
        piece = _piece_row(conn, code)
        if piece["status"] == status:
            raise StateError(f"piece {piece['code']} is already {status}", code="no_change")
        if status in ("fitting", "assigned", "in_use"):
            raise StateError(
                f"{status} is reached through an assignment, not directly",
                code="use_assignment",
            )
        live = conn.execute(
            "SELECT COUNT(*) AS n FROM wig_assignments WHERE piece_id = ?"
            " AND status IN ('reserved', 'fitted', 'active')",
            (piece["id"],),
        ).fetchone()["n"]
        if live and status in ("retired", "cleaning", "repair"):
            raise StateError(
                f"piece {piece['code']} has a live assignment; return it first",
                code="piece_assigned",
            )
        if piece["status"] == "retired":
            raise StateError(f"piece {piece['code']} is retired", code="piece_retired")
        conn.execute("UPDATE wig_pieces SET status = ? WHERE id = ?", (status, piece["id"]))
        audit.record(
            conn,
            actor,
            "wigs.piece_status",
            "wig_piece",
            int(piece["id"]),
            {"code": piece["code"], "from": piece["status"], "to": status},
        )
    return get_piece(conn, code)


# -------------------------------------------------------------- assignments


def _assignment_view(conn: sqlite3.Connection, assignment_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, w.code AS piece_code, pe.code AS person_code,"
        " pr.code AS production_code FROM wig_assignments a"
        " JOIN wig_pieces w ON w.id = a.piece_id"
        " JOIN people pe ON pe.id = a.person_id"
        " JOIN productions pr ON pr.id = a.production_id WHERE a.id = ?",
        (assignment_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"assignment {assignment_id} not found", code="assignment_not_found")
    return dict(row)


def assign_piece(
    conn: sqlite3.Connection,
    actor: str,
    piece_code: str,
    *,
    person_code: str,
    production_code: str,
    role_name: str,
    starts_on: str,
    ends_on: str,
) -> dict[str, Any]:
    """Reserve a piece for a performer on a production."""
    with mutate(conn):
        piece = _piece_row(conn, piece_code)
        person = people.get_person(conn, person_code)
        production = productions.get_production(conn, production_code)
        start = parse_date(starts_on, "starts_on")
        end = parse_date(ends_on, "ends_on")
        if end < start:
            raise ValidationError("ends_on is before starts_on", code="bad_date_range")
        if piece["status"] in ("retired", "cleaning", "repair"):
            raise StateError(
                f"piece {piece['code']} is {piece['status']}", code="piece_unavailable"
            )
        if int(piece["uses_count"]) >= int(piece["lifespan_uses"]):
            raise StateError(
                f"piece {piece['code']} has reached its lifespan of"
                f" {piece['lifespan_uses']} uses",
                code="piece_worn_out",
            )
        if person["status"] != "active":
            raise StateError(f"person {person['code']} is not active", code="person_inactive")
        clash = conn.execute(
            "SELECT id FROM wig_assignments WHERE piece_id = ?"
            " AND status IN ('reserved', 'fitted', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (piece["id"], end.isoformat(), start.isoformat()),
        ).fetchone()
        if clash:
            raise ConflictError(
                f"piece {piece['code']} is already assigned over those dates",
                code="piece_double_booked",
            )
        worn = conn.execute(
            "SELECT id FROM wig_assignments WHERE person_id = ? AND production_id = ?"
            " AND status IN ('reserved', 'fitted', 'active')"
            " AND starts_on <= ? AND ends_on >= ?",
            (person["id"], production["id"], end.isoformat(), start.isoformat()),
        ).fetchone()
        if worn:
            raise ConflictError(
                f"{person['code']} already wears a piece in {production['code']}"
                " over those dates",
                code="person_already_wigged",
            )
        cursor = conn.execute(
            "INSERT INTO wig_assignments (piece_id, person_id, production_id, role_name,"
            " starts_on, ends_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                piece["id"],
                person["id"],
                production["id"],
                clean_text(role_name, "role_name"),
                start.isoformat(),
                end.isoformat(),
            ),
        )
        conn.execute(
            "UPDATE wig_pieces SET status = 'fitting' WHERE id = ? AND status = 'in_stock'",
            (piece["id"],),
        )
        audit.record(
            conn,
            actor,
            "wigs.assign",
            "wig_assignment",
            int(cursor.lastrowid or 0),
            {"piece": piece["code"], "person": person["code"], "production": production["code"]},
        )
        assignment_id = int(cursor.lastrowid or 0)
    return _assignment_view(conn, assignment_id)


def record_fitting(
    conn: sqlite3.Connection,
    actor: str,
    assignment_id: int,
    *,
    fitted_on: str,
    head_circumference_mm: int,
    notes: str = "",
) -> dict[str, Any]:
    """Record the fitting that must precede activation."""
    bounded_int(head_circumference_mm, "head_circumference_mm", minimum=300, maximum=800)
    fitted = parse_date(fitted_on, "fitted_on")
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] != "reserved":
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}, not reserved",
                code="assignment_not_reserved",
            )
        if fitted.isoformat() > assignment["ends_on"]:
            raise ValidationError("fitting is after the assignment ends", code="fitting_too_late")
        conn.execute(
            "UPDATE wig_assignments SET status = 'fitted', fitted_on = ?,"
            " head_circumference_mm = ?, fit_notes = ? WHERE id = ?",
            (
                fitted.isoformat(),
                head_circumference_mm,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
                assignment_id,
            ),
        )
        conn.execute(
            "UPDATE wig_pieces SET status = 'assigned' WHERE id = ?", (assignment["piece_id"],)
        )
        audit.record(
            conn,
            actor,
            "wigs.fitting",
            "wig_assignment",
            assignment_id,
            {"piece": assignment["piece_code"]},
        )
    return _assignment_view(conn, assignment_id)


def activate_assignment(conn: sqlite3.Connection, actor: str, assignment_id: int) -> dict[str, Any]:
    """Put a fitted piece into use, enforcing the hygiene gate."""
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] != "fitted":
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}; fit it first",
                code="assignment_not_fitted",
            )
        piece = _piece_row(conn, str(assignment["piece_code"]))
        if int(piece["uses_since_clean"]) >= int(piece["cleaning_interval_uses"]):
            raise StateError(
                f"piece {piece['code']} is due a clean"
                f" ({piece['uses_since_clean']} uses since last clean)",
                code="clean_due",
            )
        conn.execute("UPDATE wig_assignments SET status = 'active' WHERE id = ?", (assignment_id,))
        conn.execute(
            "UPDATE wig_pieces SET status = 'in_use' WHERE id = ?", (assignment["piece_id"],)
        )
        audit.record(
            conn,
            actor,
            "wigs.activate",
            "wig_assignment",
            assignment_id,
            {"piece": assignment["piece_code"]},
        )
    return _assignment_view(conn, assignment_id)


def return_piece(
    conn: sqlite3.Connection,
    actor: str,
    assignment_id: int,
    *,
    returned_on: str,
    uses: int = 1,
    condition_note: str = "",
) -> dict[str, Any]:
    """Return a piece: count uses, charge hire by started week, route to cleaning."""
    bounded_int(uses, "uses", minimum=0, maximum=1000)
    returned = parse_date(returned_on, "returned_on")
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] not in ("fitted", "active"):
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}",
                code="assignment_not_live",
            )
        if returned.isoformat() < assignment["starts_on"]:
            raise ValidationError("returned before the assignment starts", code="bad_date_range")
        piece = _piece_row(conn, str(assignment["piece_code"]))
        days = (returned - date.fromisoformat(str(assignment["starts_on"]))).days + 1
        weeks = (days + 6) // 7
        hire_cents = weeks * int(piece["hire_fee_cents_per_week"])
        uses_since = int(piece["uses_since_clean"]) + uses
        next_status = (
            "cleaning" if uses_since >= int(piece["cleaning_interval_uses"]) else "in_stock"
        )
        conn.execute(
            "UPDATE wig_assignments SET status = 'returned', returned_on = ?,"
            " uses_recorded = ?, hire_fee_cents = ?, condition_note = ? WHERE id = ?",
            (
                returned.isoformat(),
                uses,
                hire_cents,
                clean_text(condition_note, "condition_note", max_length=500, allow_empty=True),
                assignment_id,
            ),
        )
        conn.execute(
            "UPDATE wig_pieces SET status = ?, uses_count = uses_count + ?,"
            " uses_since_clean = ? WHERE id = ?",
            (next_status, uses, uses_since, assignment["piece_id"]),
        )
        audit.record(
            conn,
            actor,
            "wigs.return",
            "wig_assignment",
            assignment_id,
            {
                "piece": assignment["piece_code"],
                "uses": uses,
                "hire_cents": hire_cents,
                "next_status": next_status,
            },
        )
    view = _assignment_view(conn, assignment_id)
    view["piece_status"] = next_status
    view["hire_weeks"] = weeks
    return view


def cancel_assignment(conn: sqlite3.Connection, actor: str, assignment_id: int) -> dict[str, Any]:
    """Cancel a reserved/fitted assignment and free the piece."""
    with mutate(conn):
        assignment = _assignment_view(conn, assignment_id)
        if assignment["status"] not in ("reserved", "fitted"):
            raise StateError(
                f"assignment {assignment_id} is {assignment['status']}",
                code="assignment_not_cancellable",
            )
        conn.execute(
            "UPDATE wig_assignments SET status = 'cancelled' WHERE id = ?", (assignment_id,)
        )
        conn.execute(
            "UPDATE wig_pieces SET status = 'in_stock' WHERE id = ?"
            " AND status IN ('fitting', 'assigned')",
            (assignment["piece_id"],),
        )
        audit.record(
            conn,
            actor,
            "wigs.cancel",
            "wig_assignment",
            assignment_id,
            {"piece": assignment["piece_code"]},
        )
    return _assignment_view(conn, assignment_id)


def list_assignments(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Assignments, optionally filtered."""
    if status is not None:
        _choice(status, ASSIGNMENT_STATUSES, "status")
    rows = conn.execute(
        "SELECT a.*, w.code AS piece_code, pe.code AS person_code,"
        " pr.code AS production_code FROM wig_assignments a"
        " JOIN wig_pieces w ON w.id = a.piece_id"
        " JOIN people pe ON pe.id = a.person_id"
        " JOIN productions pr ON pr.id = a.production_id ORDER BY a.starts_on, a.id"
    ).fetchall()
    views = rows_list(rows)
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        views = [v for v in views if v["production_code"] == wanted]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


# ------------------------------------------------------------------ designs


def _design_view(conn: sqlite3.Connection, design_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, pe.code AS person_code, pr.code AS production_code"
        " FROM makeup_designs d JOIN people pe ON pe.id = d.person_id"
        " JOIN productions pr ON pr.id = d.production_id WHERE d.id = ?",
        (design_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup design {design_id} not found", code="design_not_found")
    return dict(row)


def add_design(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    person_code: str,
    role_name: str,
    designer: str,
    application_minutes: int,
    removal_minutes: int = 10,
    allergen_notes: str = "",
    products: str = "",
) -> dict[str, Any]:
    """Draft a makeup design for a performer in a role."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        person = people.get_person(conn, person_code)
        bounded_int(application_minutes, "application_minutes", minimum=1, maximum=600)
        bounded_int(removal_minutes, "removal_minutes", minimum=0, maximum=600)
        live = conn.execute(
            "SELECT id FROM makeup_designs WHERE production_id = ? AND person_id = ?"
            " AND role_name = ? AND status IN ('draft', 'approved')",
            (production["id"], person["id"], clean_text(role_name, "role_name")),
        ).fetchone()
        if live:
            raise ConflictError(
                f"{person['code']} already has a live design for {role_name}"
                f" in {production['code']}; archive it first",
                code="design_exists",
            )
        cursor = conn.execute(
            "INSERT INTO makeup_designs (production_id, person_id, role_name, designer,"
            " application_minutes, removal_minutes, allergen_notes, products)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                person["id"],
                clean_text(role_name, "role_name"),
                clean_text(designer, "designer"),
                application_minutes,
                removal_minutes,
                clean_text(allergen_notes, "allergen_notes", max_length=500, allow_empty=True),
                clean_text(products, "products", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "wigs.design_add",
            "makeup_design",
            int(cursor.lastrowid or 0),
            {"production": production["code"], "person": person["code"]},
        )
        design_id = int(cursor.lastrowid or 0)
    return _design_view(conn, design_id)


def decide_design(
    conn: sqlite3.Connection,
    actor: str,
    design_id: int,
    *,
    approve: bool,
    decided_by: str,
) -> dict[str, Any]:
    """Approve or archive a design; the designer cannot approve their own."""
    with mutate(conn):
        design = _design_view(conn, design_id)
        if design["status"] != "draft":
            raise StateError(f"design {design_id} is {design['status']}", code="design_not_draft")
        decider = clean_text(decided_by, "decided_by")
        if approve and decider.lower() == str(design["designer"]).lower():
            raise StateError("the designer cannot approve their own design", code="self_approval")
        new_status = "approved" if approve else "archived"
        conn.execute(
            "UPDATE makeup_designs SET status = ?, approved_by = ? WHERE id = ?",
            (new_status, decider if approve else "", design_id),
        )
        audit.record(
            conn,
            actor,
            "wigs.design_decide",
            "makeup_design",
            design_id,
            {"to": new_status, "by": decider},
        )
    return _design_view(conn, design_id)


def archive_design(conn: sqlite3.Connection, actor: str, design_id: int) -> dict[str, Any]:
    """Archive an approved design (e.g. recast)."""
    with mutate(conn):
        design = _design_view(conn, design_id)
        if design["status"] == "archived":
            raise StateError(f"design {design_id} is already archived", code="no_change")
        conn.execute("UPDATE makeup_designs SET status = 'archived' WHERE id = ?", (design_id,))
        audit.record(conn, actor, "wigs.design_archive", "makeup_design", design_id, {})
    return _design_view(conn, design_id)


def list_designs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Makeup designs, optionally filtered."""
    if status is not None:
        _choice(status, DESIGN_STATUSES, "status")
    rows = conn.execute(
        "SELECT d.*, pe.code AS person_code, pr.code AS production_code"
        " FROM makeup_designs d JOIN people pe ON pe.id = d.person_id"
        " JOIN productions pr ON pr.id = d.production_id ORDER BY pr.code, pe.code"
    ).fetchall()
    views = rows_list(rows)
    if production_code is not None:
        wanted = clean_code(production_code, "production code")
        views = [v for v in views if v["production_code"] == wanted]
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


# ------------------------------------------------------------- makeup stock


def _stock_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM makeup_stock WHERE code = ?", (clean_code(code, "stock code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup stock {code} not found", code="stock_not_found")
    return dict(row)


def add_stock(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    product: str,
    category: str,
    unit_cost_cents: int = 0,
    reorder_level: int = 0,
    expiry_on: str = "",
    requires_patch_test: bool = False,
    allergen_flags: str = "",
) -> dict[str, Any]:
    """Register a makeup consumable line."""
    _choice(category, STOCK_CATEGORIES, "category")
    stock_code = clean_code(code, "stock code")
    bounded_int(unit_cost_cents, "unit_cost_cents", minimum=0, maximum=10_000_000)
    bounded_int(reorder_level, "reorder_level", minimum=0, maximum=100_000)
    expiry = parse_date(expiry_on, "expiry_on").isoformat() if expiry_on else None
    with mutate(conn):
        if conn.execute("SELECT id FROM makeup_stock WHERE code = ?", (stock_code,)).fetchone():
            raise ConflictError(f"stock {stock_code} already exists", code="stock_exists")
        cursor = conn.execute(
            "INSERT INTO makeup_stock (code, product, category, unit_cost_cents,"
            " reorder_level, expiry_on, requires_patch_test, allergen_flags)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stock_code,
                clean_text(product, "product"),
                category,
                unit_cost_cents,
                reorder_level,
                expiry,
                int(requires_patch_test),
                clean_text(allergen_flags, "allergen_flags", max_length=200, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "wigs.stock_add",
            "makeup_stock",
            int(cursor.lastrowid or 0),
            {"code": stock_code, "category": category},
        )
    return get_stock(conn, stock_code)


def get_stock(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One stock line with low-stock flag."""
    row = _stock_row(conn, code)
    row["low_stock"] = int(row["quantity_units"]) <= int(row["reorder_level"])
    return row


def list_stock(conn: sqlite3.Connection, *, category: str | None = None) -> list[dict[str, Any]]:
    """All stock lines, optionally by category."""
    if category is not None:
        _choice(category, STOCK_CATEGORIES, "category")
    rows = rows_list(conn.execute("SELECT * FROM makeup_stock ORDER BY code").fetchall())
    for row in rows:
        row["low_stock"] = int(row["quantity_units"]) <= int(row["reorder_level"])
    if category is not None:
        rows = [r for r in rows if r["category"] == category]
    return rows


def record_patch_test(
    conn: sqlite3.Connection,
    actor: str,
    stock_code: str,
    *,
    person_code: str,
    tested_on: str,
    result: str,
    tested_by: str,
) -> dict[str, Any]:
    """Record a patch test; a pass is valid for a fixed window."""
    _choice(result, PATCH_RESULTS, "result")
    with mutate(conn):
        stock = _stock_row(conn, stock_code)
        person = people.get_person(conn, person_code)
        tested = parse_date(tested_on, "tested_on")
        valid_until = tested + timedelta(days=PATCH_TEST_VALID_DAYS)
        cursor = conn.execute(
            "INSERT INTO makeup_patch_tests (stock_id, person_id, tested_on, result,"
            " tested_by, valid_until) VALUES (?, ?, ?, ?, ?, ?)",
            (
                stock["id"],
                person["id"],
                tested.isoformat(),
                result,
                clean_text(tested_by, "tested_by"),
                valid_until.isoformat(),
            ),
        )
        audit.record(
            conn,
            actor,
            "wigs.patch_test",
            "makeup_patch_test",
            int(cursor.lastrowid or 0),
            {"stock": stock["code"], "person": person["code"], "result": result},
        )
        test_id = int(cursor.lastrowid or 0)
    row = conn.execute(
        "SELECT t.*, s.code AS stock_code, pe.code AS person_code"
        " FROM makeup_patch_tests t JOIN makeup_stock s ON s.id = t.stock_id"
        " JOIN people pe ON pe.id = t.person_id WHERE t.id = ?",
        (test_id,),
    ).fetchone()
    return dict(row)


def _patch_gate(conn: sqlite3.Connection, stock: dict[str, Any], person_id: int, on: date) -> None:
    latest = conn.execute(
        "SELECT result, valid_until FROM makeup_patch_tests"
        " WHERE stock_id = ? AND person_id = ? AND tested_on <= ?"
        " ORDER BY tested_on DESC, id DESC LIMIT 1",
        (stock["id"], person_id, on.isoformat()),
    ).fetchone()
    if latest is None:
        raise StateError(
            f"{stock['code']} requires a patch test before issue", code="patch_test_required"
        )
    if latest["result"] != "pass":
        raise StateError(f"latest patch test for {stock['code']} failed", code="patch_test_failed")
    if latest["valid_until"] < on.isoformat():
        raise StateError(
            f"patch test for {stock['code']} expired {latest['valid_until']}",
            code="patch_test_expired",
        )


def move_stock(
    conn: sqlite3.Connection,
    actor: str,
    stock_code: str,
    *,
    kind: str,
    units: int,
    moved_on: str,
    person_code: str = "",
    production_code: str = "",
    note: str = "",
) -> dict[str, Any]:
    """Ledger one stock movement, enforcing expiry and patch-test gates."""
    _choice(kind, MOVEMENT_KINDS, "kind")
    bounded_int(units, "units", minimum=1, maximum=100_000)
    with mutate(conn):
        stock = _stock_row(conn, stock_code)
        moved = parse_date(moved_on, "moved_on")
        person = people.get_person(conn, person_code) if person_code else None
        production = productions.get_production(conn, production_code) if production_code else None
        if kind == "issue":
            if stock["expiry_on"] and stock["expiry_on"] < moved.isoformat():
                raise StateError(
                    f"{stock['code']} expired {stock['expiry_on']}; waste it, do not issue it",
                    code="stock_expired",
                )
            if int(stock["quantity_units"]) < units:
                raise ConflictError(
                    f"only {stock['quantity_units']} unit(s) of {stock['code']} on the shelf",
                    code="insufficient_stock",
                )
            if stock["requires_patch_test"]:
                if person is None:
                    raise ValidationError(
                        f"{stock['code']} requires a patch test; name the person",
                        code="patch_test_required",
                    )
                _patch_gate(conn, stock, int(person["id"]), moved)
        if kind in ("return", "waste") and int(stock["quantity_units"]) < units and kind == "waste":
            raise ConflictError(
                f"only {stock['quantity_units']} unit(s) of {stock['code']} to waste",
                code="insufficient_stock",
            )
        delta = units if kind in ("restock", "return") else -units
        value_cents = units * int(stock["unit_cost_cents"])
        cursor = conn.execute(
            "INSERT INTO makeup_movements (stock_id, kind, units, moved_on, person_id,"
            " production_id, value_cents, note) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                stock["id"],
                kind,
                units,
                moved.isoformat(),
                person["id"] if person else None,
                production["id"] if production else None,
                value_cents,
                clean_text(note, "note", max_length=500, allow_empty=True),
            ),
        )
        conn.execute(
            "UPDATE makeup_stock SET quantity_units = quantity_units + ? WHERE id = ?",
            (delta, stock["id"]),
        )
        audit.record(
            conn,
            actor,
            "wigs.stock_move",
            "makeup_stock",
            int(stock["id"]),
            {"code": stock["code"], "kind": kind, "units": units},
        )
        movement_id = int(cursor.lastrowid or 0)
    row = conn.execute(
        "SELECT m.*, s.code AS stock_code, pe.code AS person_code,"
        " pr.code AS production_code FROM makeup_movements m"
        " JOIN makeup_stock s ON s.id = m.stock_id"
        " LEFT JOIN people pe ON pe.id = m.person_id"
        " LEFT JOIN productions pr ON pr.id = m.production_id WHERE m.id = ?",
        (movement_id,),
    ).fetchone()
    view = dict(row)
    view["quantity_units"] = int(stock["quantity_units"]) + delta
    return view


def list_movements(
    conn: sqlite3.Connection, *, stock_code: str | None = None
) -> list[dict[str, Any]]:
    """Stock movement ledger, optionally for one line."""
    rows = conn.execute(
        "SELECT m.*, s.code AS stock_code, pe.code AS person_code,"
        " pr.code AS production_code FROM makeup_movements m"
        " JOIN makeup_stock s ON s.id = m.stock_id"
        " LEFT JOIN people pe ON pe.id = m.person_id"
        " LEFT JOIN productions pr ON pr.id = m.production_id"
        " ORDER BY m.moved_on, m.id"
    ).fetchall()
    views = rows_list(rows)
    if stock_code is not None:
        wanted = clean_code(stock_code, "stock code")
        views = [v for v in views if v["stock_code"] == wanted]
    return views


# ---------------------------------------------------------------- care jobs


def _care_view(conn: sqlite3.Connection, care_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS piece_code FROM wig_care_jobs c"
        " JOIN wig_pieces w ON w.id = c.piece_id WHERE c.id = ?",
        (care_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"care job {care_id} not found", code="care_not_found")
    return dict(row)


def schedule_care(
    conn: sqlite3.Connection,
    actor: str,
    piece_code: str,
    *,
    kind: str,
    due_on: str,
    vendor: str = "",
    cost_cents: int = 0,
) -> dict[str, Any]:
    """Schedule a clean/restyle/repair for a piece."""
    _choice(kind, CARE_KINDS, "kind")
    bounded_int(cost_cents, "cost_cents", minimum=0, maximum=10_000_000)
    with mutate(conn):
        piece = _piece_row(conn, piece_code)
        if piece["status"] == "retired":
            raise StateError(f"piece {piece['code']} is retired", code="piece_retired")
        due = parse_date(due_on, "due_on").isoformat()
        open_job = conn.execute(
            "SELECT id FROM wig_care_jobs WHERE piece_id = ? AND kind = ?"
            " AND status = 'scheduled'",
            (piece["id"], kind),
        ).fetchone()
        if open_job:
            raise ConflictError(
                f"piece {piece['code']} already has a scheduled {kind}",
                code="care_already_scheduled",
            )
        cursor = conn.execute(
            "INSERT INTO wig_care_jobs (piece_id, kind, due_on, vendor, cost_cents)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                piece["id"],
                kind,
                due,
                clean_text(vendor, "vendor", max_length=120, allow_empty=True),
                cost_cents,
            ),
        )
        audit.record(
            conn,
            actor,
            "wigs.care_schedule",
            "wig_care_job",
            int(cursor.lastrowid or 0),
            {"piece": piece["code"], "kind": kind},
        )
        care_id = int(cursor.lastrowid or 0)
    return _care_view(conn, care_id)


def complete_care(
    conn: sqlite3.Connection,
    actor: str,
    care_id: int,
    *,
    done_on: str,
    lifespan_extension_uses: int = 0,
) -> dict[str, Any]:
    """Complete a care job; a clean resets hygiene, repair may extend life."""
    bounded_int(lifespan_extension_uses, "lifespan_extension_uses", minimum=0, maximum=100_000)
    with mutate(conn):
        job = _care_view(conn, care_id)
        if job["status"] != "scheduled":
            raise StateError(f"care job {care_id} is {job['status']}", code="care_not_scheduled")
        if lifespan_extension_uses and job["kind"] != "repair":
            raise ValidationError(
                "only a repair can extend a piece lifespan", code="extension_needs_repair"
            )
        done = parse_date(done_on, "done_on").isoformat()
        piece = _piece_row(conn, str(job["piece_code"]))
        conn.execute(
            "UPDATE wig_care_jobs SET status = 'done', done_on = ? WHERE id = ?",
            (done, care_id),
        )
        if job["kind"] == "clean":
            conn.execute(
                "UPDATE wig_pieces SET uses_since_clean = 0, last_cleaned_on = ?,"
                " status = CASE WHEN status = 'cleaning' THEN 'in_stock' ELSE status END"
                " WHERE id = ?",
                (done, piece["id"]),
            )
        elif job["kind"] == "repair":
            conn.execute(
                "UPDATE wig_pieces SET lifespan_uses = lifespan_uses + ?,"
                " status = CASE WHEN status = 'repair' THEN 'in_stock' ELSE status END"
                " WHERE id = ?",
                (lifespan_extension_uses, piece["id"]),
            )
        audit.record(
            conn,
            actor,
            "wigs.care_complete",
            "wig_care_job",
            care_id,
            {"piece": piece["code"], "kind": job["kind"]},
        )
    return _care_view(conn, care_id)


def cancel_care(conn: sqlite3.Connection, actor: str, care_id: int) -> dict[str, Any]:
    """Cancel a scheduled care job."""
    with mutate(conn):
        job = _care_view(conn, care_id)
        if job["status"] != "scheduled":
            raise StateError(f"care job {care_id} is {job['status']}", code="care_not_scheduled")
        conn.execute("UPDATE wig_care_jobs SET status = 'cancelled' WHERE id = ?", (care_id,))
        audit.record(conn, actor, "wigs.care_cancel", "wig_care_job", care_id, {})
    return _care_view(conn, care_id)


def list_care(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Care jobs, optionally filtered."""
    if status is not None:
        _choice(status, CARE_STATUSES, "status")
    rows = conn.execute(
        "SELECT c.*, w.code AS piece_code FROM wig_care_jobs c"
        " JOIN wig_pieces w ON w.id = c.piece_id ORDER BY c.due_on, c.id"
    ).fetchall()
    views = rows_list(rows)
    if status is not None:
        views = [v for v in views if v["status"] == status]
    return views


# ------------------------------------------------------------------ reports


def readiness_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """What a production still needs from wig & makeup."""
    production = productions.get_production(conn, production_code)
    assignments = list_assignments(conn, production_code=production_code)
    live = [a for a in assignments if a["status"] in LIVE_ASSIGNMENT_STATUSES]
    designs = list_designs(conn, production_code=production_code)
    pieces = {p["code"]: p for p in list_pieces(conn)}
    clean_due = [
        a["piece_code"] for a in live if pieces.get(str(a["piece_code"]), {}).get("clean_due")
    ]
    unfitted = [a for a in live if a["status"] == "reserved"]
    unapproved = [d for d in designs if d["status"] == "draft"]
    approved_people = {d["person_code"] for d in designs if d["status"] == "approved"}
    without_design = sorted(
        {str(a["person_code"]) for a in live} - {str(p) for p in approved_people}
    )
    ready = not (unfitted or unapproved or clean_due or without_design)
    return {
        "production_code": production["code"],
        "ready": ready,
        "live_assignments": len(live),
        "unfitted": len(unfitted),
        "unapproved_designs": len(unapproved),
        "clean_due_pieces": sorted(set(clean_due)),
        "performers_without_approved_design": without_design,
        "total_application_minutes": sum(
            int(d["application_minutes"]) for d in designs if d["status"] == "approved"
        ),
    }


def hygiene_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Overdue cleans, expired/low stock and expiring patch tests."""
    moment = parse_date(as_of, "as_of")
    pieces = list_pieces(conn)
    clean_due = [p for p in pieces if p["clean_due"] and p["status"] != "retired"]
    worn = [p for p in pieces if p["uses_remaining"] == 0 and p["status"] != "retired"]
    stock = list_stock(conn)
    expired = [
        s
        for s in stock
        if s["expiry_on"] and s["expiry_on"] < moment.isoformat() and int(s["quantity_units"]) > 0
    ]
    low = [s for s in stock if s["low_stock"]]
    horizon = (moment + timedelta(days=30)).isoformat()
    expiring_tests = rows_list(
        conn.execute(
            "SELECT t.*, s.code AS stock_code, pe.code AS person_code"
            " FROM makeup_patch_tests t JOIN makeup_stock s ON s.id = t.stock_id"
            " JOIN people pe ON pe.id = t.person_id"
            " WHERE t.result = 'pass' AND t.valid_until >= ? AND t.valid_until <= ?"
            " ORDER BY t.valid_until",
            (moment.isoformat(), horizon),
        ).fetchall()
    )
    overdue_care = [
        c for c in list_care(conn, status="scheduled") if c["due_on"] < moment.isoformat()
    ]
    return {
        "as_of": moment.isoformat(),
        "clean_due": clean_due,
        "clean_due_count": len(clean_due),
        "worn_out": worn,
        "expired_stock": expired,
        "low_stock": low,
        "patch_tests_expiring_30d": expiring_tests,
        "overdue_care": overdue_care,
    }


def money_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Purchase value, hire fees, care costs and makeup at cost."""
    piece_row = conn.execute(
        "SELECT COALESCE(SUM(purchase_cents), 0) AS purchase,"
        " COALESCE(SUM(CASE WHEN status <> 'retired' THEN purchase_cents ELSE 0 END), 0)"
        " AS live_value, COUNT(*) AS pieces FROM wig_pieces"
    ).fetchone()
    hire = conn.execute(
        "SELECT COALESCE(SUM(hire_fee_cents), 0) AS total FROM wig_assignments"
        " WHERE status = 'returned'"
    ).fetchone()["total"]
    care = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM wig_care_jobs" " WHERE status = 'done'"
    ).fetchone()["total"]
    movements = conn.execute(
        "SELECT kind, COALESCE(SUM(value_cents), 0) AS total, COALESCE(SUM(units), 0)"
        " AS units FROM makeup_movements GROUP BY kind"
    ).fetchall()
    by_kind = {
        str(r["kind"]): {"value_cents": int(r["total"]), "units": int(r["units"])}
        for r in movements
    }
    shelf = conn.execute(
        "SELECT COALESCE(SUM(quantity_units * unit_cost_cents), 0) AS total" " FROM makeup_stock"
    ).fetchone()["total"]
    return {
        "pieces": int(piece_row["pieces"]),
        "purchase_cents": int(piece_row["purchase"]),
        "live_piece_value_cents": int(piece_row["live_value"]),
        "hire_fee_cents": int(hire),
        "care_cost_cents": int(care),
        "makeup_movements": by_kind,
        "makeup_shelf_value_cents": int(shelf),
    }
