"""Makeup and prosthetics: designs, patch tests, sessions, hygiene.

The ``wig`` module owns pieces (wigs, facial hair, prosthetic pieces)
and the looks designed around them. This module is the **application
operation** in the makeup room on the day: which design is applied to
whom, by which artist, in which chair, from which batch of product,
with which tools -- and the gates that keep skin and stock safe.

Rules are enforced, not merely recorded:

* a **design** is per production and character (optionally a scripted
  role), with application/removal minutes and a prosthetic flag. It
  walks ``draft -> approved -> archived``; approval is a
  separation-of-duties step the named designer cannot perform, and
  only an approved design may be booked into a session;
* **products** carry consumable **batches** by lot with expiry dates
  and unit costs. Applying a product deducts stock first-expiry,
  first-out across live batches, never from an expired, quarantined
  or discarded batch, and the cost lands on the session in exact
  cents. Unused quantity of a reusable product may be returned to
  its batch; **single-use** product, once applied, can never be
  returned or reissued;
* a product flagged as needing a **patch test** may only be applied
  to a person whose latest patch test for that product is a pass
  still inside its validity window on the session date. A later fail
  overrides an earlier pass, and an expired pass is no pass;
* a **session** books a subject, an artist and a chair for a window,
  optionally against a performance of the production. Subject,
  artist and chair are each refused double-booking against live
  sessions. The session walks ``scheduled -> in_progress ->
  completed`` with cancelled/no-show branches; product is applied
  and tools are checked out only while it is in progress, and
  completion is refused while tools are still checked out;
* **tools** (brushes, sponges, applicators) walk ``clean -> in_use
  -> dirty -> clean`` through the cleaning log: only a clean tool
  may be checked out, a returned reusable tool is dirty until a
  cleaning entry passes (a failed clean leaves it dirty), and a
  single-use tool is discarded on return and can never be issued
  again;
* a **quick change** plots a timed transformation between two looks
  as ordered steps, each optionally owned by an artist. It is
  feasible when the steps fit the available window; verification is
  refused while it does not fit or while a step's artist is already
  committed to an overlapping verified change, and the margin is
  always reported in seconds.

Reports cover patch-test expiries and failures, stock expiry and
low stock with shelf value, the makeup plot for one performance
(sessions in chair order with designs, products, tools and quick
changes), and a digest of expiring patch tests and stock, dirty
tools, infeasible quick changes and sessions still to run.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from itertools import pairwise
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

DESIGN_STATUSES = ("draft", "approved", "archived")
PRODUCT_CATEGORIES = (
    "foundation",
    "powder",
    "paint",
    "adhesive",
    "remover",
    "prosthetic_material",
    "single_use",
    "other",
)
PRODUCT_STATUSES = ("active", "discontinued")
BATCH_STATUSES = ("active", "quarantined", "discarded")
PATCH_RESULTS = ("pass", "fail")
SESSION_STATUSES = ("scheduled", "in_progress", "completed", "cancelled", "no_show")
LIVE_SESSION_STATUSES = ("scheduled", "in_progress")
TOOL_KINDS = ("brush", "sponge", "applicator", "palette", "airbrush", "other")
TOOL_STATUSES = ("clean", "in_use", "dirty", "discarded", "retired")
CLEANING_RESULTS = ("pass", "fail")
QUICK_CHANGE_STATUSES = ("planned", "verified", "cancelled")
PATCH_TEST_VALID_DAYS = 180
MAX_SESSION_MINUTES = 12 * 60


# ----------------------------------------------------------------- fetchers


def _design_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, pr.code AS production_code, r.code AS role_code,"
        " p.code AS designer_code, p.name AS designer_name"
        " FROM makeup_ops_designs d JOIN productions pr ON pr.id = d.production_id"
        " LEFT JOIN roles r ON r.id = d.role_id"
        " LEFT JOIN people p ON p.id = d.designer_person_id WHERE d.code = ?",
        (clean_code(code, "design code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup design {code} not found", code="makeup_design_not_found")
    return dict(row)


def _product_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM makeup_ops_products WHERE code = ?", (clean_code(code, "product code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup product {code} not found", code="makeup_product_not_found")
    return dict(row)


def _batch_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, p.code AS product_code, p.name AS product_name,"
        " p.category AS product_category FROM makeup_ops_batches b"
        " JOIN makeup_ops_products p ON p.id = b.product_id WHERE b.code = ?",
        (clean_code(code, "batch code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup batch {code} not found", code="makeup_batch_not_found")
    return dict(row)


def _session_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, d.code AS design_code,"
        " d.character_name, p.code AS person_code, p.name AS person_name,"
        " a.code AS artist_code, a.name AS artist_name"
        " FROM makeup_ops_sessions s JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN makeup_ops_designs d ON d.id = s.design_id"
        " JOIN people p ON p.id = s.person_id"
        " JOIN people a ON a.id = s.artist_id WHERE s.code = ?",
        (clean_code(code, "session code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup session {code} not found", code="makeup_session_not_found")
    return dict(row)


def _tool_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM makeup_ops_tools WHERE code = ?", (clean_code(code, "tool code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"makeup tool {code} not found", code="makeup_tool_not_found")
    return dict(row)


def _change_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT q.*, pr.code AS production_code, p.code AS person_code,"
        " p.name AS person_name FROM makeup_ops_quick_changes q"
        " JOIN productions pr ON pr.id = q.production_id"
        " JOIN people p ON p.id = q.person_id WHERE q.code = ?",
        (clean_code(code, "quick change code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"quick change {code} not found", code="makeup_quick_change_not_found")
    return dict(row)


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    return dict(row)


# ------------------------------------------------------------------ designs


def add_design(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    character_name: str,
    application_minutes: int,
    role_code: str | None = None,
    designer_code: str | None = None,
    removal_minutes: int = 0,
    prosthetic: bool = False,
    allergen_notes: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Draft one makeup/prosthetic design for a character."""
    actor = require_actor(actor)
    design_code = clean_code(code, "design code")
    bounded_int(application_minutes, "application_minutes", minimum=1, maximum=480)
    bounded_int(removal_minutes, "removal_minutes", minimum=0, maximum=480)
    with mutate(conn):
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
                raise StateError(
                    f"role {role['code']} is cut from {production['code']}", code="role_cut"
                )
            role_id = int(role["id"])
        designer_id: int | None = None
        if designer_code is not None:
            designer_id = int(active_person(conn, designer_code, "designer")["id"])
        if conn.execute(
            "SELECT id FROM makeup_ops_designs WHERE code = ?", (design_code,)
        ).fetchone():
            raise ConflictError(
                f"makeup design {design_code} already exists", code="makeup_design_exists"
            )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_designs (code, production_id, role_id,"
            " character_name, designer_person_id, application_minutes,"
            " removal_minutes, prosthetic, allergen_notes, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                design_code,
                production["id"],
                role_id,
                clean_text(character_name, "character_name", max_length=120),
                designer_id,
                application_minutes,
                removal_minutes,
                int(prosthetic),
                clean_text(allergen_notes, "allergen_notes", max_length=1000, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.design_add",
            "makeup_design",
            int(cursor.lastrowid or 0),
            {"code": design_code, "production": production["code"]},
        )
    return get_design(conn, design_code)


def get_design(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One design with its session count."""
    design = _design_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS sessions FROM makeup_ops_sessions WHERE design_id = ?",
        (design["id"],),
    ).fetchone()
    design["sessions"] = int(row["sessions"])
    design["prosthetic"] = bool(design["prosthetic"])
    return design


def list_designs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Designs by production and character, optionally filtered."""
    if status is not None:
        choice(status, DESIGN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("d.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("d.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT d.code FROM makeup_ops_designs d {where}"
        " ORDER BY d.production_id, d.character_name, d.code",
        params,
    ).fetchall()
    return [get_design(conn, str(row["code"])) for row in rows]


def approve_design(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Approve a draft design; the designer cannot approve their own."""
    actor = require_actor(actor)
    with mutate(conn):
        design = _design_record(conn, code)
        if design["status"] != "draft":
            raise StateError(
                f"makeup design {design['code']} is {design['status']} and cannot be approved",
                code="bad_design_transition",
            )
        if (
            design["designer_name"]
            and actor.strip().lower() == str(design["designer_name"]).strip().lower()
        ):
            raise StateError(
                f"{actor} designed {design['code']}; approval needs a second pair of eyes",
                code="design_self_approval",
            )
        conn.execute(
            "UPDATE makeup_ops_designs SET status = 'approved', approved_by = ? WHERE id = ?",
            (actor, design["id"]),
        )
        audit.record(
            conn,
            actor,
            "makeup.design_approve",
            "makeup_design",
            int(design["id"]),
            {"code": design["code"]},
        )
    return get_design(conn, code)


def archive_design(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Archive a design; refused while live sessions use it."""
    actor = require_actor(actor)
    with mutate(conn):
        design = _design_record(conn, code)
        if design["status"] == "archived":
            raise StateError(
                f"makeup design {design['code']} is already archived", code="no_change"
            )
        live = conn.execute(
            "SELECT code FROM makeup_ops_sessions WHERE design_id = ?"
            " AND status IN ('scheduled', 'in_progress') ORDER BY starts_at LIMIT 1",
            (design["id"],),
        ).fetchone()
        if live is not None:
            raise StateError(
                f"design {design['code']} is booked into live session {live['code']}",
                code="design_in_use",
            )
        conn.execute(
            "UPDATE makeup_ops_designs SET status = 'archived' WHERE id = ?", (design["id"],)
        )
        audit.record(
            conn,
            actor,
            "makeup.design_archive",
            "makeup_design",
            int(design["id"]),
            {"code": design["code"]},
        )
    return get_design(conn, code)


# --------------------------------------------------------- products / stock


def add_product(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    category: str,
    unit: str = "unit",
    requires_patch_test: bool = False,
    single_use: bool = False,
    reorder_level: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one makeup product line."""
    actor = require_actor(actor)
    product_code = clean_code(code, "product code")
    choice(category, PRODUCT_CATEGORIES, "category")
    bounded_int(reorder_level, "reorder_level", minimum=0, maximum=1_000_000)
    if category == "single_use" and not single_use:
        raise ValidationError(
            "a single_use category product must be flagged single-use",
            code="bad_product_flags",
        )
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM makeup_ops_products WHERE code = ?", (product_code,)
        ).fetchone():
            raise ConflictError(
                f"makeup product {product_code} already exists", code="makeup_product_exists"
            )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_products (code, name, category, unit,"
            " requires_patch_test, single_use, reorder_level, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                product_code,
                clean_text(name, "name"),
                category,
                clean_text(unit, "unit", max_length=40),
                int(requires_patch_test),
                int(single_use),
                reorder_level,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.product_add",
            "makeup_product",
            int(cursor.lastrowid or 0),
            {"code": product_code, "category": category},
        )
    return get_product(conn, product_code)


def _stock_on_hand(conn: sqlite3.Connection, product_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity_on_hand), 0) AS n FROM makeup_ops_batches"
        " WHERE product_id = ? AND status = 'active'",
        (product_id,),
    ).fetchone()
    return int(row["n"])


def get_product(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One product with live stock and low-stock flag."""
    product = _product_record(conn, code)
    product["on_hand"] = _stock_on_hand(conn, int(product["id"]))
    product["low_stock"] = product["on_hand"] <= int(product["reorder_level"])
    product["requires_patch_test"] = bool(product["requires_patch_test"])
    product["single_use"] = bool(product["single_use"])
    return product


def list_products(
    conn: sqlite3.Connection,
    *,
    category: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Products by name, optionally filtered."""
    if category is not None:
        choice(category, PRODUCT_CATEGORIES, "category")
    if status is not None:
        choice(status, PRODUCT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if category is not None:
        clauses.append("category = ?")
        params.append(category)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM makeup_ops_products {where} ORDER BY name, code", params
    ).fetchall()
    return [get_product(conn, str(row["code"])) for row in rows]


def discontinue_product(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Discontinue a product line; existing batches stay on record."""
    actor = require_actor(actor)
    with mutate(conn):
        product = _product_record(conn, code)
        if product["status"] == "discontinued":
            raise StateError(
                f"makeup product {product['code']} is already discontinued", code="no_change"
            )
        conn.execute(
            "UPDATE makeup_ops_products SET status = 'discontinued' WHERE id = ?", (product["id"],)
        )
        audit.record(
            conn,
            actor,
            "makeup.product_discontinue",
            "makeup_product",
            int(product["id"]),
            {"code": product["code"]},
        )
    return get_product(conn, code)


def add_batch(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    product_code: str,
    lot: str,
    received_on: str,
    expires_on: str,
    quantity: int,
    unit_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Receive one batch/lot of a product onto the shelf."""
    actor = require_actor(actor)
    batch_code = clean_code(code, "batch code")
    bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
    bounded_cents(unit_cost_cents, "unit_cost_cents", maximum=10_000_000)
    received = parse_date(received_on, "received_on")
    expires = parse_date(expires_on, "expires_on")
    if expires < received:
        raise ValidationError("expires_on must not precede received_on", code="bad_batch_dates")
    with mutate(conn):
        product = _product_record(conn, product_code)
        if product["status"] == "discontinued":
            raise StateError(
                f"makeup product {product['code']} is discontinued", code="product_discontinued"
            )
        clean_lot = clean_text(lot, "lot", max_length=64)
        if conn.execute(
            "SELECT id FROM makeup_ops_batches WHERE code = ?", (batch_code,)
        ).fetchone():
            raise ConflictError(
                f"makeup batch {batch_code} already exists", code="makeup_batch_exists"
            )
        clash = conn.execute(
            "SELECT code FROM makeup_ops_batches WHERE product_id = ? AND lot = ?",
            (product["id"], clean_lot),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"lot {clean_lot} of {product['code']} is already batch {clash['code']}",
                code="makeup_lot_exists",
            )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_batches (code, product_id, lot, received_on,"
            " expires_on, quantity_on_hand, unit_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                batch_code,
                product["id"],
                clean_lot,
                received.isoformat(),
                expires.isoformat(),
                quantity,
                unit_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.batch_add",
            "makeup_batch",
            int(cursor.lastrowid or 0),
            {"code": batch_code, "product": product["code"], "lot": clean_lot},
        )
    return get_batch(conn, batch_code)


def get_batch(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One batch with its shelf value."""
    batch = _batch_record(conn, code)
    batch["value_cents"] = int(batch["quantity_on_hand"]) * int(batch["unit_cost_cents"])
    return batch


def list_batches(
    conn: sqlite3.Connection,
    *,
    product_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Batches in expiry order, optionally filtered."""
    if status is not None:
        choice(status, BATCH_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if product_code is not None:
        clauses.append("b.product_id = ?")
        params.append(_product_record(conn, product_code)["id"])
    if status is not None:
        clauses.append("b.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT b.code FROM makeup_ops_batches b {where} ORDER BY b.expires_on, b.code", params
    ).fetchall()
    return [get_batch(conn, str(row["code"])) for row in rows]


def set_batch_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Quarantine, release or discard a batch.

    Discarding is final and zeroes the shelf count; quarantined stock
    is never applied but keeps its count for investigation.
    """
    actor = require_actor(actor)
    choice(status, BATCH_STATUSES, "status")
    with mutate(conn):
        batch = _batch_record(conn, code)
        if batch["status"] == "discarded":
            raise StateError(f"makeup batch {batch['code']} is discarded", code="batch_discarded")
        if batch["status"] == status:
            raise StateError(f"makeup batch {batch['code']} is already {status}", code="no_change")
        if status == "discarded":
            conn.execute(
                "UPDATE makeup_ops_batches SET status = 'discarded', quantity_on_hand = 0"
                " WHERE id = ?",
                (batch["id"],),
            )
        else:
            conn.execute(
                "UPDATE makeup_ops_batches SET status = ? WHERE id = ?", (status, batch["id"])
            )
        audit.record(
            conn,
            actor,
            "makeup.batch_status",
            "makeup_batch",
            int(batch["id"]),
            {"code": batch["code"], "to": status},
        )
    return get_batch(conn, code)


# -------------------------------------------------------------- patch tests


def record_patch_test(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    product_code: str,
    tested_on: str,
    result: str,
    valid_days: int = PATCH_TEST_VALID_DAYS,
    tester: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record one patch test; the latest result governs the gate."""
    actor = require_actor(actor)
    test_code = clean_code(code, "patch test code")
    choice(result, PATCH_RESULTS, "result")
    bounded_int(valid_days, "valid_days", minimum=1, maximum=730)
    tested = parse_date(tested_on, "tested_on")
    with mutate(conn):
        person = active_person(conn, person_code, "person")
        product = _product_record(conn, product_code)
        expires = tested + timedelta(days=valid_days)
        if conn.execute(
            "SELECT id FROM makeup_ops_patch_tests WHERE code = ?", (test_code,)
        ).fetchone():
            raise ConflictError(f"patch test {test_code} already exists", code="patch_test_exists")
        cursor = conn.execute(
            "INSERT INTO makeup_ops_patch_tests (code, person_id, product_id,"
            " tested_on, result, valid_days, expires_on, tester, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                test_code,
                person["id"],
                product["id"],
                tested.isoformat(),
                result,
                valid_days,
                expires.isoformat(),
                clean_text(tester, "tester", max_length=120, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.patch_test",
            "makeup_patch_test",
            int(cursor.lastrowid or 0),
            {
                "code": test_code,
                "person": person["code"],
                "product": product["code"],
                "result": result,
            },
        )
    return get_patch_test(conn, test_code)


def _patch_view(conn: sqlite3.Connection, test_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, p.code AS person_code, p.name AS person_name,"
        " pr.code AS product_code, pr.name AS product_name"
        " FROM makeup_ops_patch_tests t JOIN people p ON p.id = t.person_id"
        " JOIN makeup_ops_products pr ON pr.id = t.product_id WHERE t.id = ?",
        (test_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError("patch test not found", code="patch_test_not_found")
    return dict(row)


def get_patch_test(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One patch test with person and product resolved."""
    row = conn.execute(
        "SELECT id FROM makeup_ops_patch_tests WHERE code = ?",
        (clean_code(code, "patch test code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"patch test {code} not found", code="patch_test_not_found")
    return _patch_view(conn, int(row["id"]))


def list_patch_tests(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    product_code: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """Patch tests newest first, optionally filtered."""
    if result is not None:
        choice(result, PATCH_RESULTS, "result")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("t.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if product_code is not None:
        clauses.append("t.product_id = ?")
        params.append(_product_record(conn, product_code)["id"])
    if result is not None:
        clauses.append("t.result = ?")
        params.append(result)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT t.id FROM makeup_ops_patch_tests t {where}"
        " ORDER BY t.tested_on DESC, t.id DESC",
        params,
    ).fetchall()
    return [_patch_view(conn, int(row["id"])) for row in rows]


def latest_patch_test(
    conn: sqlite3.Connection, person_id: int, product_id: int, on: date
) -> dict[str, Any] | None:
    """The governing patch test for a person/product on a date."""
    row = conn.execute(
        "SELECT * FROM makeup_ops_patch_tests WHERE person_id = ? AND product_id = ?"
        " AND tested_on <= ? ORDER BY tested_on DESC, id DESC LIMIT 1",
        (person_id, product_id, on.isoformat()),
    ).fetchone()
    return dict(row) if row is not None else None


def patch_gate(
    conn: sqlite3.Connection,
    person: dict[str, Any],
    product: dict[str, Any],
    on: date,
) -> None:
    """Refuse applying a patch-gated product without a current pass."""
    if not product["requires_patch_test"]:
        return
    latest = latest_patch_test(conn, int(person["id"]), int(product["id"]), on)
    if latest is None:
        raise StateError(
            f"{product['code']} needs a patch test and {person['code']}"
            " has never had one for it",
            code="patch_test_missing",
        )
    if latest["result"] == "fail":
        raise StateError(
            f"{person['code']}'s latest patch test for {product['code']}"
            f" failed on {latest['tested_on']}",
            code="patch_test_failed",
        )
    if str(latest["expires_on"]) < on.isoformat():
        raise StateError(
            f"{person['code']}'s patch test for {product['code']} expired"
            f" {latest['expires_on']}",
            code="patch_test_expired",
        )


# ----------------------------------------------------------------- sessions


def _check_session_conflicts(
    conn: sqlite3.Connection,
    *,
    person_id: int,
    artist_id: int,
    chair: str,
    starts: datetime,
    ends: datetime,
) -> None:
    rows = conn.execute(
        "SELECT s.*, p.code AS person_code, a.code AS artist_code"
        " FROM makeup_ops_sessions s JOIN people p ON p.id = s.person_id"
        " JOIN people a ON a.id = s.artist_id"
        " WHERE s.status IN ('scheduled', 'in_progress')"
        " AND s.starts_at < ? AND ? < s.ends_at ORDER BY s.starts_at, s.code",
        (format_datetime(ends), format_datetime(starts)),
    ).fetchall()
    for row in rows:
        other = dict(row)
        if int(other["artist_id"]) == artist_id:
            raise ConflictError(
                f"artist {other['artist_code']} is already in session {other['code']}"
                f" ({other['starts_at']} to {other['ends_at']})",
                code="artist_double_booked",
            )
        if int(other["person_id"]) == person_id:
            raise ConflictError(
                f"{other['person_code']} is already in session {other['code']}"
                f" ({other['starts_at']} to {other['ends_at']})",
                code="subject_double_booked",
            )
        if str(other["chair"]).lower() == chair.lower():
            raise ConflictError(
                f"chair {chair} is taken by session {other['code']}"
                f" ({other['starts_at']} to {other['ends_at']})",
                code="chair_double_booked",
            )


def add_session(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    person_code: str,
    artist_code: str,
    chair: str,
    starts_at: str,
    ends_at: str,
    design_code: str | None = None,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Book one makeup session: subject, artist and chair.

    An approved design of the same production may be attached, and a
    performance of the production may anchor the session (the session
    must then end by curtain-up). Subject, artist and chair are each
    refused double-booking.
    """
    actor = require_actor(actor)
    session_code = clean_code(code, "session code")
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_session_times")
    if int((ends - starts).total_seconds()) // 60 > MAX_SESSION_MINUTES:
        raise ValidationError(
            "a makeup session may not exceed twelve hours", code="session_too_long"
        )
    clean_chair = clean_text(chair, "chair", max_length=60)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        person = active_person(conn, person_code, "person")
        artist = active_person(conn, artist_code, "artist")
        if person["id"] == artist["id"]:
            raise ValidationError(
                "the artist cannot be their own subject in a booked session",
                code="artist_is_subject",
            )
        design_id: int | None = None
        if design_code is not None:
            design = _design_record(conn, design_code)
            if int(design["production_id"]) != int(production["id"]):
                raise ValidationError(
                    f"design {design['code']} belongs to {design['production_code']},"
                    f" not {production['code']}",
                    code="design_production_mismatch",
                )
            if design["status"] != "approved":
                raise StateError(
                    f"design {design['code']} is {design['status']}; only an approved"
                    " design may be booked",
                    code="design_not_approved",
                )
            design_id = int(design["id"])
        if performance_id is not None:
            performance = _performance(conn, performance_id)
            if int(performance["production_id"]) != int(production["id"]):
                raise ValidationError(
                    f"performance #{performance_id} is {performance['production_code']},"
                    f" not {production['code']}",
                    code="performance_production_mismatch",
                )
            if performance["status"] in ("cancelled", "postponed"):
                raise StateError(
                    f"performance #{performance_id} is {performance['status']}",
                    code="performance_not_live",
                )
            if format_datetime(ends) > str(performance["starts_at"]):
                raise ValidationError(
                    f"the session must end by curtain-up ({performance['starts_at']})",
                    code="session_after_curtain",
                )
        if conn.execute(
            "SELECT id FROM makeup_ops_sessions WHERE code = ?", (session_code,)
        ).fetchone():
            raise ConflictError(
                f"makeup session {session_code} already exists", code="makeup_session_exists"
            )
        _check_session_conflicts(
            conn,
            person_id=int(person["id"]),
            artist_id=int(artist["id"]),
            chair=clean_chair,
            starts=starts,
            ends=ends,
        )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_sessions (code, production_id, performance_id,"
            " design_id, person_id, artist_id, chair, starts_at, ends_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                session_code,
                production["id"],
                performance_id,
                design_id,
                person["id"],
                artist["id"],
                clean_chair,
                format_datetime(starts),
                format_datetime(ends),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.session_add",
            "makeup_session",
            int(cursor.lastrowid or 0),
            {"code": session_code, "person": person["code"], "artist": artist["code"]},
        )
    return get_session(conn, session_code)


def _session_applications(conn: sqlite3.Connection, session_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ap.*, pr.code AS product_code, pr.name AS product_name,"
        " b.code AS batch_code, b.lot FROM makeup_ops_applications ap"
        " JOIN makeup_ops_products pr ON pr.id = ap.product_id"
        " JOIN makeup_ops_batches b ON b.id = ap.batch_id"
        " WHERE ap.session_id = ? ORDER BY ap.id",
        (session_id,),
    ).fetchall()
    applications = []
    for row in rows:
        application = dict(row)
        used = int(application["quantity"]) - int(application["returned_quantity"])
        application["used_quantity"] = used
        application["cost_cents"] = used * int(application["unit_cost_cents"])
        applications.append(application)
    return applications


def _session_tools(conn: sqlite3.Connection, session_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT co.*, t.code AS tool_code, t.name AS tool_name, t.kind,"
        " t.single_use, t.status AS tool_status FROM makeup_ops_tool_checkouts co"
        " JOIN makeup_ops_tools t ON t.id = co.tool_id WHERE co.session_id = ?"
        " ORDER BY co.id",
        (session_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_session(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One session with applications, tools and total product cost."""
    session = _session_record(conn, code)
    session["applications"] = _session_applications(conn, int(session["id"]))
    session["tools"] = _session_tools(conn, int(session["id"]))
    session["product_cost_cents"] = sum(
        int(application["cost_cents"]) for application in session["applications"]
    )
    session["tools_out"] = sum(1 for tool in session["tools"] if tool["returned_at"] is None)
    return session


def list_sessions(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    person_code: str | None = None,
    artist_code: str | None = None,
    status: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Sessions in start order, optionally filtered."""
    if status is not None:
        choice(status, SESSION_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("s.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if person_code is not None:
        clauses.append("s.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if artist_code is not None:
        clauses.append("s.artist_id = ?")
        params.append(people.get_person(conn, artist_code)["id"])
    if status is not None:
        clauses.append("s.status = ?")
        params.append(status)
    if performance_id is not None:
        clauses.append("s.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.code FROM makeup_ops_sessions s {where} ORDER BY s.starts_at, s.chair, s.code",
        params,
    ).fetchall()
    return [get_session(conn, str(row["code"])) for row in rows]


def start_session(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Start a scheduled session (subject in the chair)."""
    actor = require_actor(actor)
    started = parse_datetime(at, "at")
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "scheduled":
            raise StateError(
                f"makeup session {session['code']} is {session['status']} and cannot start",
                code="bad_session_transition",
            )
        conn.execute(
            "UPDATE makeup_ops_sessions SET status = 'in_progress', started_at = ? WHERE id = ?",
            (format_datetime(started), session["id"]),
        )
        audit.record(
            conn,
            actor,
            "makeup.session_start",
            "makeup_session",
            int(session["id"]),
            {"code": session["code"]},
        )
    return get_session(conn, code)


def complete_session(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Complete a session; tools must all be back first."""
    actor = require_actor(actor)
    completed = parse_datetime(at, "at")
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "in_progress":
            raise StateError(
                f"makeup session {session['code']} is {session['status']} and cannot complete",
                code="bad_session_transition",
            )
        if format_datetime(completed) < str(session["started_at"]):
            raise ValidationError("completion precedes the session start", code="bad_session_times")
        out = conn.execute(
            "SELECT t.code FROM makeup_ops_tool_checkouts co"
            " JOIN makeup_ops_tools t ON t.id = co.tool_id"
            " WHERE co.session_id = ? AND co.returned_at IS NULL ORDER BY t.code LIMIT 1",
            (session["id"],),
        ).fetchone()
        if out is not None:
            raise StateError(
                f"tool {out['code']} is still checked out to session {session['code']}",
                code="tools_still_out",
            )
        conn.execute(
            "UPDATE makeup_ops_sessions SET status = 'completed', completed_at = ? WHERE id = ?",
            (format_datetime(completed), session["id"]),
        )
        audit.record(
            conn,
            actor,
            "makeup.session_complete",
            "makeup_session",
            int(session["id"]),
            {"code": session["code"]},
        )
    return get_session(conn, code)


def cancel_session(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str
) -> dict[str, Any]:
    """Cancel a scheduled session, with a reason."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "scheduled":
            raise StateError(
                f"makeup session {session['code']} is {session['status']} and cannot be cancelled",
                code="bad_session_transition",
            )
        conn.execute(
            "UPDATE makeup_ops_sessions SET status = 'cancelled', cancel_reason = ? WHERE id = ?",
            (clean_reason, session["id"]),
        )
        audit.record(
            conn,
            actor,
            "makeup.session_cancel",
            "makeup_session",
            int(session["id"]),
            {"code": session["code"], "reason": clean_reason},
        )
    return get_session(conn, code)


def no_show_session(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Mark a scheduled session's subject as a no-show."""
    actor = require_actor(actor)
    with mutate(conn):
        session = _session_record(conn, code)
        if session["status"] != "scheduled":
            raise StateError(
                f"makeup session {session['code']} is {session['status']}",
                code="bad_session_transition",
            )
        conn.execute(
            "UPDATE makeup_ops_sessions SET status = 'no_show' WHERE id = ?", (session["id"],)
        )
        audit.record(
            conn,
            actor,
            "makeup.session_no_show",
            "makeup_session",
            int(session["id"]),
            {"code": session["code"]},
        )
    return get_session(conn, code)


# -------------------------------------------------------------- applications


def apply_product(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    product_code: str,
    *,
    quantity: int,
    at: str,
) -> dict[str, Any]:
    """Apply product in a running session, deducting stock FEFO.

    The patch-test gate is judged on the session date. Stock comes
    from live batches earliest-expiry first, never expired or
    quarantined; if live stock cannot cover the quantity the whole
    application is refused and nothing is deducted. The returned
    session carries one application row per batch touched.
    """
    actor = require_actor(actor)
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    applied = parse_datetime(at, "at")
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "in_progress":
            raise StateError(
                f"makeup session {session['code']} is {session['status']};"
                " product is applied only while it runs",
                code="session_not_running",
            )
        product = _product_record(conn, product_code)
        if product["status"] == "discontinued":
            raise StateError(
                f"makeup product {product['code']} is discontinued", code="product_discontinued"
            )
        person = {"id": session["person_id"], "code": session["person_code"]}
        on = parse_datetime(str(session["starts_at"])).date()
        patch_gate(conn, person, product, on)
        batches = conn.execute(
            "SELECT * FROM makeup_ops_batches WHERE product_id = ? AND status = 'active'"
            " AND expires_on >= ? AND quantity_on_hand > 0"
            " ORDER BY expires_on, received_on, code",
            (product["id"], on.isoformat()),
        ).fetchall()
        available = sum(int(batch["quantity_on_hand"]) for batch in batches)
        if available < quantity:
            raise StateError(
                f"only {available} usable {product['unit']}(s) of {product['code']}"
                f" on the shelf; {quantity} asked",
                code="insufficient_stock",
            )
        remaining = quantity
        touched: list[str] = []
        for batch_row in batches:
            if remaining == 0:
                break
            batch = dict(batch_row)
            take = min(remaining, int(batch["quantity_on_hand"]))
            conn.execute(
                "UPDATE makeup_ops_batches SET quantity_on_hand = quantity_on_hand - ?"
                " WHERE id = ?",
                (take, batch["id"]),
            )
            conn.execute(
                "INSERT INTO makeup_ops_applications (session_id, product_id, batch_id,"
                " quantity, unit_cost_cents, applied_at) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    session["id"],
                    product["id"],
                    batch["id"],
                    take,
                    batch["unit_cost_cents"],
                    format_datetime(applied),
                ),
            )
            touched.append(str(batch["code"]))
            remaining -= take
        audit.record(
            conn,
            actor,
            "makeup.apply",
            "makeup_session",
            int(session["id"]),
            {
                "code": session["code"],
                "product": product["code"],
                "quantity": quantity,
                "batches": touched,
            },
        )
    return get_session(conn, session_code)


def return_product(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    product_code: str,
    *,
    quantity: int,
) -> dict[str, Any]:
    """Return unused reusable product to its batches.

    Single-use product can never come back. Returns restock the
    batches the application drew from, latest application first, and
    never more than was applied and not yet returned. An expired
    batch refuses its share back.
    """
    actor = require_actor(actor)
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] not in ("in_progress", "completed"):
            raise StateError(
                f"makeup session {session['code']} is {session['status']}",
                code="session_not_running",
            )
        product = _product_record(conn, product_code)
        if product["single_use"]:
            raise StateError(
                f"{product['code']} is single-use; applied quantity cannot be returned"
                " or reissued",
                code="single_use_no_return",
            )
        on = parse_datetime(str(session["starts_at"])).date()
        rows = conn.execute(
            "SELECT ap.*, b.expires_on, b.status AS batch_status, b.code AS batch_code"
            " FROM makeup_ops_applications ap JOIN makeup_ops_batches b ON b.id = ap.batch_id"
            " WHERE ap.session_id = ? AND ap.product_id = ?"
            " AND ap.quantity > ap.returned_quantity ORDER BY ap.id DESC",
            (session["id"], product["id"]),
        ).fetchall()
        returnable = sum(int(row["quantity"]) - int(row["returned_quantity"]) for row in rows)
        if returnable < quantity:
            raise StateError(
                f"only {returnable} {product['unit']}(s) of {product['code']}"
                f" can come back from session {session['code']}",
                code="return_exceeds_applied",
            )
        remaining = quantity
        for row in rows:
            if remaining == 0:
                break
            if row["batch_status"] != "active" or str(row["expires_on"]) < on.isoformat():
                raise StateError(
                    f"batch {row['batch_code']} is {row['batch_status']}"
                    f" (expires {row['expires_on']}); its share cannot be restocked",
                    code="batch_not_restockable",
                )
            give = min(remaining, int(row["quantity"]) - int(row["returned_quantity"]))
            conn.execute(
                "UPDATE makeup_ops_applications SET returned_quantity ="
                " returned_quantity + ? WHERE id = ?",
                (give, row["id"]),
            )
            conn.execute(
                "UPDATE makeup_ops_batches SET quantity_on_hand = quantity_on_hand + ?"
                " WHERE id = ?",
                (give, row["batch_id"]),
            )
            remaining -= give
        audit.record(
            conn,
            actor,
            "makeup.return",
            "makeup_session",
            int(session["id"]),
            {"code": session["code"], "product": product["code"], "quantity": quantity},
        )
    return get_session(conn, session_code)


# -------------------------------------------------------------------- tools


def add_tool(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    single_use: bool = False,
    notes: str = "",
) -> dict[str, Any]:
    """Register one makeup tool, clean and ready."""
    actor = require_actor(actor)
    tool_code = clean_code(code, "tool code")
    choice(kind, TOOL_KINDS, "kind")
    with mutate(conn):
        if conn.execute("SELECT id FROM makeup_ops_tools WHERE code = ?", (tool_code,)).fetchone():
            raise ConflictError(
                f"makeup tool {tool_code} already exists", code="makeup_tool_exists"
            )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_tools (code, name, kind, single_use, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                tool_code,
                clean_text(name, "name"),
                kind,
                int(single_use),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.tool_add",
            "makeup_tool",
            int(cursor.lastrowid or 0),
            {"code": tool_code, "kind": kind},
        )
    return get_tool(conn, tool_code)


def get_tool(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One tool with its cleaning history count."""
    tool = _tool_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS cleanings FROM makeup_ops_cleaning_log WHERE tool_id = ?",
        (tool["id"],),
    ).fetchone()
    tool["cleanings"] = int(row["cleanings"])
    tool["single_use"] = bool(tool["single_use"])
    return tool


def list_tools(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Tools by kind and name, optionally filtered."""
    if kind is not None:
        choice(kind, TOOL_KINDS, "kind")
    if status is not None:
        choice(status, TOOL_STATUSES, "status")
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
        f"SELECT code FROM makeup_ops_tools {where} ORDER BY kind, name, code", params
    ).fetchall()
    return [get_tool(conn, str(row["code"])) for row in rows]


def checkout_tool(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    tool_code: str,
    *,
    at: str,
) -> dict[str, Any]:
    """Check a clean tool out to a running session.

    Dirty, in-use, discarded and retired tools are all refused with
    the reason named: hygiene gates reuse.
    """
    actor = require_actor(actor)
    checked = parse_datetime(at, "at")
    with mutate(conn):
        session = _session_record(conn, session_code)
        if session["status"] != "in_progress":
            raise StateError(
                f"makeup session {session['code']} is {session['status']}",
                code="session_not_running",
            )
        tool = _tool_record(conn, tool_code)
        if tool["status"] != "clean":
            raise StateError(
                f"tool {tool['code']} is {tool['status']}; only a clean tool may be issued",
                code="tool_not_clean",
            )
        conn.execute(
            "INSERT INTO makeup_ops_tool_checkouts (tool_id, session_id, checked_out_at)"
            " VALUES (?, ?, ?)",
            (tool["id"], session["id"], format_datetime(checked)),
        )
        conn.execute(
            "UPDATE makeup_ops_tools SET status = 'in_use', uses = uses + 1 WHERE id = ?",
            (tool["id"],),
        )
        audit.record(
            conn,
            actor,
            "makeup.tool_checkout",
            "makeup_tool",
            int(tool["id"]),
            {"code": tool["code"], "session": session["code"]},
        )
    return get_tool(conn, tool_code)


def return_tool(
    conn: sqlite3.Connection,
    actor: str,
    session_code: str,
    tool_code: str,
    *,
    at: str,
) -> dict[str, Any]:
    """Return a tool from a session.

    A reusable tool comes back dirty and stays unusable until a
    cleaning entry passes; a single-use tool is discarded and can
    never be issued again.
    """
    actor = require_actor(actor)
    returned = parse_datetime(at, "at")
    with mutate(conn):
        session = _session_record(conn, session_code)
        tool = _tool_record(conn, tool_code)
        row = conn.execute(
            "SELECT * FROM makeup_ops_tool_checkouts WHERE tool_id = ? AND session_id = ?"
            " AND returned_at IS NULL ORDER BY id DESC LIMIT 1",
            (tool["id"], session["id"]),
        ).fetchone()
        if row is None:
            raise StateError(
                f"tool {tool['code']} is not checked out to session {session['code']}",
                code="tool_not_checked_out",
            )
        if format_datetime(returned) < str(row["checked_out_at"]):
            raise ValidationError("return precedes checkout", code="bad_tool_times")
        conn.execute(
            "UPDATE makeup_ops_tool_checkouts SET returned_at = ? WHERE id = ?",
            (format_datetime(returned), row["id"]),
        )
        new_status = "discarded" if tool["single_use"] else "dirty"
        conn.execute(
            "UPDATE makeup_ops_tools SET status = ? WHERE id = ?", (new_status, tool["id"])
        )
        audit.record(
            conn,
            actor,
            "makeup.tool_return",
            "makeup_tool",
            int(tool["id"]),
            {"code": tool["code"], "session": session["code"], "to": new_status},
        )
    return get_tool(conn, tool_code)


def clean_tool(
    conn: sqlite3.Connection,
    actor: str,
    tool_code: str,
    *,
    at: str,
    method: str,
    result: str,
) -> dict[str, Any]:
    """Log a cleaning; a pass makes a dirty tool clean, a fail does not."""
    actor = require_actor(actor)
    choice(result, CLEANING_RESULTS, "result")
    cleaned = parse_datetime(at, "at")
    with mutate(conn):
        tool = _tool_record(conn, tool_code)
        if tool["status"] != "dirty":
            raise StateError(
                f"tool {tool['code']} is {tool['status']}; only a dirty tool is cleaned",
                code="tool_not_dirty",
            )
        conn.execute(
            "INSERT INTO makeup_ops_cleaning_log (tool_id, cleaned_at, method, result,"
            " cleaned_by) VALUES (?, ?, ?, ?, ?)",
            (
                tool["id"],
                format_datetime(cleaned),
                clean_text(method, "method", max_length=200),
                result,
                actor,
            ),
        )
        if result == "pass":
            conn.execute(
                "UPDATE makeup_ops_tools SET status = 'clean', last_cleaned_at = ? WHERE id = ?",
                (format_datetime(cleaned), tool["id"]),
            )
        audit.record(
            conn,
            actor,
            "makeup.tool_clean",
            "makeup_tool",
            int(tool["id"]),
            {"code": tool["code"], "result": result},
        )
    return get_tool(conn, tool_code)


def retire_tool(conn: sqlite3.Connection, actor: str, tool_code: str) -> dict[str, Any]:
    """Retire a tool; refused while it is checked out."""
    actor = require_actor(actor)
    with mutate(conn):
        tool = _tool_record(conn, tool_code)
        if tool["status"] in ("retired", "discarded"):
            raise StateError(f"tool {tool['code']} is {tool['status']}", code="no_change")
        if tool["status"] == "in_use":
            raise StateError(f"tool {tool['code']} is checked out", code="tool_in_use")
        conn.execute("UPDATE makeup_ops_tools SET status = 'retired' WHERE id = ?", (tool["id"],))
        audit.record(
            conn,
            actor,
            "makeup.tool_retire",
            "makeup_tool",
            int(tool["id"]),
            {"code": tool["code"]},
        )
    return get_tool(conn, tool_code)


# ------------------------------------------------------------ quick changes


def add_quick_change(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    person_code: str,
    from_label: str,
    to_label: str,
    starts_at: str,
    available_seconds: int,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Plot one quick change with its available window in seconds."""
    actor = require_actor(actor)
    change_code = clean_code(code, "quick change code")
    bounded_int(available_seconds, "available_seconds", minimum=1, maximum=7200)
    starts = parse_datetime(starts_at, "starts_at")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        person = active_person(conn, person_code, "person")
        if performance_id is not None:
            performance = _performance(conn, performance_id)
            if int(performance["production_id"]) != int(production["id"]):
                raise ValidationError(
                    f"performance #{performance_id} is {performance['production_code']},"
                    f" not {production['code']}",
                    code="performance_production_mismatch",
                )
        if conn.execute(
            "SELECT id FROM makeup_ops_quick_changes WHERE code = ?", (change_code,)
        ).fetchone():
            raise ConflictError(
                f"quick change {change_code} already exists",
                code="makeup_quick_change_exists",
            )
        cursor = conn.execute(
            "INSERT INTO makeup_ops_quick_changes (code, production_id, performance_id,"
            " person_id, from_label, to_label, starts_at, available_seconds, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                change_code,
                production["id"],
                performance_id,
                person["id"],
                clean_text(from_label, "from_label", max_length=120),
                clean_text(to_label, "to_label", max_length=120),
                format_datetime(starts),
                available_seconds,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.quick_change_add",
            "makeup_quick_change",
            int(cursor.lastrowid or 0),
            {"code": change_code, "person": person["code"]},
        )
    return get_quick_change(conn, change_code)


def _change_steps(conn: sqlite3.Connection, change_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT st.*, p.code AS artist_code FROM makeup_ops_quick_change_steps st"
        " LEFT JOIN people p ON p.id = st.artist_id WHERE st.change_id = ?"
        " ORDER BY st.sequence",
        (change_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_quick_change(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One quick change with steps, required seconds and margin."""
    change = _change_record(conn, code)
    change["steps"] = _change_steps(conn, int(change["id"]))
    change["required_seconds"] = sum(int(step["seconds"]) for step in change["steps"])
    change["margin_seconds"] = int(change["available_seconds"]) - change["required_seconds"]
    change["feasible"] = bool(change["steps"]) and change["margin_seconds"] >= 0
    return change


def list_quick_changes(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Quick changes in start order, optionally filtered."""
    if status is not None:
        choice(status, QUICK_CHANGE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("q.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("q.status = ?")
        params.append(status)
    if performance_id is not None:
        clauses.append("q.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT q.code FROM makeup_ops_quick_changes q {where} ORDER BY q.starts_at, q.code",
        params,
    ).fetchall()
    return [get_quick_change(conn, str(row["code"])) for row in rows]


def add_quick_change_step(
    conn: sqlite3.Connection,
    actor: str,
    change_code: str,
    *,
    sequence: int,
    description: str,
    seconds: int,
    artist_code: str | None = None,
) -> dict[str, Any]:
    """Add one timed step to a planned quick change."""
    actor = require_actor(actor)
    bounded_int(sequence, "sequence", minimum=1, maximum=200)
    bounded_int(seconds, "seconds", minimum=1, maximum=3600)
    with mutate(conn):
        change = _change_record(conn, change_code)
        if change["status"] != "planned":
            raise StateError(
                f"quick change {change['code']} is {change['status']}; its plot is fixed",
                code="change_not_planned",
            )
        artist_id: int | None = None
        if artist_code is not None:
            artist_id = int(active_person(conn, artist_code, "artist")["id"])
        clash = conn.execute(
            "SELECT id FROM makeup_ops_quick_change_steps WHERE change_id = ? AND sequence = ?",
            (change["id"], sequence),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"quick change {change['code']} already has a step {sequence}",
                code="quick_change_step_exists",
            )
        conn.execute(
            "INSERT INTO makeup_ops_quick_change_steps (change_id, sequence,"
            " description, seconds, artist_id) VALUES (?, ?, ?, ?, ?)",
            (
                change["id"],
                sequence,
                clean_text(description, "description", max_length=300),
                seconds,
                artist_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "makeup.quick_change_step",
            "makeup_quick_change",
            int(change["id"]),
            {"code": change["code"], "sequence": sequence, "seconds": seconds},
        )
    return get_quick_change(conn, change_code)


def verify_quick_change(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Verify a quick change fits its window and its artists are free.

    Feasibility is arithmetic: the steps must fit the available
    seconds. An artist named on a step must not already be committed
    to an overlapping verified change (windows are the available
    seconds from each start), and the subject cannot be changing in
    two places at once either.
    """
    actor = require_actor(actor)
    with mutate(conn):
        change = get_quick_change(conn, code)
        if change["status"] != "planned":
            raise StateError(
                f"quick change {change['code']} is {change['status']}",
                code="bad_change_transition",
            )
        if not change["steps"]:
            raise StateError(
                f"quick change {change['code']} has no steps plotted", code="change_no_steps"
            )
        sequences = [int(step["sequence"]) for step in change["steps"]]
        if sequences != list(range(1, len(sequences) + 1)):
            raise StateError(
                f"quick change {change['code']} steps are numbered {sequences};"
                " the plot must run 1..n without gaps",
                code="change_step_gap",
            )
        if change["margin_seconds"] < 0:
            raise StateError(
                f"quick change {change['code']} needs {change['required_seconds']}s"
                f" in a {change['available_seconds']}s window"
                f" (short {-int(change['margin_seconds'])}s)",
                code="change_infeasible",
            )
        starts = parse_datetime(str(change["starts_at"]))
        ends = starts + timedelta(seconds=int(change["available_seconds"]))
        artist_ids = {
            int(step["artist_id"]) for step in change["steps"] if step["artist_id"] is not None
        }
        others = conn.execute(
            "SELECT q.*, p.code AS person_code FROM makeup_ops_quick_changes q"
            " JOIN people p ON p.id = q.person_id"
            " WHERE q.status = 'verified' AND q.id <> ? ORDER BY q.starts_at, q.code",
            (change["id"],),
        ).fetchall()
        for row in others:
            other = dict(row)
            other_start = parse_datetime(str(other["starts_at"]))
            other_end = other_start + timedelta(seconds=int(other["available_seconds"]))
            if not (starts < other_end and other_start < ends):
                continue
            if int(other["person_id"]) == int(change["person_id"]):
                raise ConflictError(
                    f"{change['person_code']} already has verified change"
                    f" {other['code']} overlapping this window",
                    code="subject_double_booked",
                )
            other_artists = {
                int(step["artist_id"])
                for step in _change_steps(conn, int(other["id"]))
                if step["artist_id"] is not None
            }
            shared = artist_ids & other_artists
            if shared:
                artist = conn.execute(
                    "SELECT code FROM people WHERE id = ?", (sorted(shared)[0],)
                ).fetchone()
                raise ConflictError(
                    f"artist {artist['code']} is already committed to verified"
                    f" change {other['code']} in this window",
                    code="artist_double_booked",
                )
        conn.execute(
            "UPDATE makeup_ops_quick_changes SET status = 'verified' WHERE id = ?", (change["id"],)
        )
        audit.record(
            conn,
            actor,
            "makeup.quick_change_verify",
            "makeup_quick_change",
            int(change["id"]),
            {"code": change["code"], "margin_seconds": change["margin_seconds"]},
        )
    return get_quick_change(conn, code)


def cancel_quick_change(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a planned or verified quick change."""
    actor = require_actor(actor)
    with mutate(conn):
        change = _change_record(conn, code)
        if change["status"] == "cancelled":
            raise StateError(
                f"quick change {change['code']} is already cancelled", code="no_change"
            )
        conn.execute(
            "UPDATE makeup_ops_quick_changes SET status = 'cancelled' WHERE id = ?", (change["id"],)
        )
        audit.record(
            conn,
            actor,
            "makeup.quick_change_cancel",
            "makeup_quick_change",
            int(change["id"]),
            {"code": change["code"]},
        )
    return get_quick_change(conn, code)


# ------------------------------------------------------------------ reports


def patch_expiry_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> dict[str, Any]:
    """Governing patch tests expiring soon, expired, or failed.

    Only the latest test per person/product governs, so the report is
    built from those: passes expiring inside the window, passes
    already expired, and latest-result failures.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    horizon = day + timedelta(days=within_days)
    rows = conn.execute(
        "SELECT t.* FROM makeup_ops_patch_tests t WHERE t.tested_on <= ?"
        " AND NOT EXISTS (SELECT 1 FROM makeup_ops_patch_tests newer"
        "  WHERE newer.person_id = t.person_id AND newer.product_id = t.product_id"
        "  AND newer.tested_on <= ?"
        "  AND (newer.tested_on > t.tested_on"
        "       OR (newer.tested_on = t.tested_on AND newer.id > t.id)))"
        " ORDER BY t.expires_on, t.code",
        (day.isoformat(), day.isoformat()),
    ).fetchall()
    expiring: list[dict[str, Any]] = []
    expired: list[dict[str, Any]] = []
    failed: list[dict[str, Any]] = []
    for row in rows:
        view = _patch_view(conn, int(row["id"]))
        if view["result"] == "fail":
            failed.append(view)
        elif str(view["expires_on"]) < day.isoformat():
            expired.append(view)
        elif str(view["expires_on"]) <= horizon.isoformat():
            expiring.append(view)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "expiring": expiring,
        "expired": expired,
        "failed": failed,
        "expiring_count": len(expiring),
        "expired_count": len(expired),
        "failed_count": len(failed),
    }


def stock_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 30) -> dict[str, Any]:
    """Shelf state: expired, expiring and low stock, with value."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    horizon = day + timedelta(days=within_days)
    batches = [
        get_batch(conn, str(row["code"]))
        for row in conn.execute(
            "SELECT code FROM makeup_ops_batches WHERE status = 'active'"
            " ORDER BY expires_on, code"
        ).fetchall()
    ]
    expired = [
        batch
        for batch in batches
        if str(batch["expires_on"]) < day.isoformat() and int(batch["quantity_on_hand"]) > 0
    ]
    expiring = [
        batch
        for batch in batches
        if day.isoformat() <= str(batch["expires_on"]) <= horizon.isoformat()
        and int(batch["quantity_on_hand"]) > 0
    ]
    products = list_products(conn, status="active")
    low = [product for product in products if product["low_stock"]]
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "expired_batches": expired,
        "expiring_batches": expiring,
        "low_stock_products": low,
        "expired_count": len(expired),
        "expiring_count": len(expiring),
        "low_stock_count": len(low),
        "shelf_value_cents": sum(int(batch["value_cents"]) for batch in batches),
        "usable_value_cents": sum(
            int(batch["value_cents"])
            for batch in batches
            if str(batch["expires_on"]) >= day.isoformat()
        ),
    }


def performance_plot(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """The makeup plot for one performance.

    Sessions anchored to the performance in chair order with design,
    subject, artist, applications, tools and cost; quick changes
    plotted against it with feasibility margins; and the chair
    timeline checked for overlaps the booking rules should already
    have prevented.
    """
    performance = _performance(conn, performance_id)
    sessions = list_sessions(conn, performance_id=performance_id)
    live = [s for s in sessions if s["status"] in (*LIVE_SESSION_STATUSES, "completed")]
    overlaps: list[dict[str, Any]] = []
    by_chair: dict[str, list[dict[str, Any]]] = {}
    for session in live:
        by_chair.setdefault(str(session["chair"]).lower(), []).append(session)
    for chair_sessions in by_chair.values():
        ordered = sorted(chair_sessions, key=lambda s: str(s["starts_at"]))
        for first, second in pairwise(ordered):
            if str(second["starts_at"]) < str(first["ends_at"]):
                overlaps.append(
                    {"chair": first["chair"], "first": first["code"], "second": second["code"]}
                )
    changes = list_quick_changes(conn, performance_id=performance_id)
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "status": performance["status"],
        "sessions": sessions,
        "quick_changes": changes,
        "chair_overlaps": overlaps,
        "total_product_cost_cents": sum(int(session["product_cost_cents"]) for session in sessions),
        "infeasible_changes": sum(
            1 for change in changes if change["status"] == "planned" and not change["feasible"]
        ),
    }


def digest(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """Expiring patch tests/stock, dirty tools, infeasible changes."""
    moment = parse_datetime(at, "at")
    today = moment.date()
    patch = patch_expiry_report(conn, as_of=today.isoformat(), within_days=30)
    stock = stock_report(conn, as_of=today.isoformat(), within_days=30)
    dirty = list_tools(conn, status="dirty")
    planned = list_quick_changes(conn, status="planned")
    infeasible = [change for change in planned if change["steps"] and not change["feasible"]]
    upcoming = conn.execute(
        "SELECT COUNT(*) AS n FROM makeup_ops_sessions WHERE status = 'scheduled'"
        " AND starts_at >= ? AND starts_at < ?",
        (
            format_datetime(moment),
            format_datetime(moment + timedelta(days=1)),
        ),
    ).fetchone()
    return {
        "at": format_datetime(moment),
        "patch_expiring_count": patch["expiring_count"],
        "patch_expired_count": patch["expired_count"],
        "patch_failed_count": patch["failed_count"],
        "stock_expired_count": stock["expired_count"],
        "stock_expiring_count": stock["expiring_count"],
        "low_stock_count": stock["low_stock_count"],
        "dirty_tools": dirty,
        "dirty_tool_count": len(dirty),
        "infeasible_quick_changes": infeasible,
        "infeasible_count": len(infeasible),
        "sessions_next_24h": int(upcoming["n"]),
        "shelf_value_cents": stock["shelf_value_cents"],
    }
