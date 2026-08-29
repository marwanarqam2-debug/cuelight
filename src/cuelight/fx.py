"""Special effects: pyro, flame, blanks, haze -- certified and logged.

Effects are the part of a show that can hurt people, so every step
is gated. An **effect** belongs to a production and walks
``designed -> approved -> installed -> retired``; approval needs a
recorded risk sign-off by a named approver. Whoever fires it needs
a current **certificate** for that effect family (pyro, flame,
firearms, laser, atmospheric) -- an expired certificate is the same
as none.

Every performance gets a **firing log** entry per effect: fired,
misfired or aborted, by whom, consuming how many units from which
consumable **batch**. Expired batches cannot be fired, a batch
cannot go negative, and a misfire opens an **incident** that blocks
further firings of that effect until it is resolved in writing.

Consumables live in licensed **stores**: each batch carries a unit
weight, and the total energetic weight in a store may not exceed
its licence limit. Reports cover a production's effects plan,
certificates about to lapse, open incidents, batch expiry and store
compliance.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, people, productions, venues
from cuelight.db import mutate, row_dict, rows_list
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

EFFECT_KINDS = (
    "pyrotechnic",
    "flame",
    "firearm_blank",
    "haze",
    "fog",
    "confetti",
    "co2_jet",
    "laser",
    "strobe",
)
EFFECT_STATUSES = ("designed", "approved", "installed", "retired")
CERT_KINDS = ("pyro", "flame", "firearms", "laser", "atmospheric")
# Which certificate family each effect kind demands of its operator.
CERT_FOR_KIND = {
    "pyrotechnic": "pyro",
    "flame": "flame",
    "firearm_blank": "firearms",
    "haze": "atmospheric",
    "fog": "atmospheric",
    "confetti": "atmospheric",
    "co2_jet": "atmospheric",
    "laser": "laser",
    "strobe": "atmospheric",
}
FIRING_OUTCOMES = ("fired", "misfire", "aborted")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
STORE_STATUSES = ("active", "suspended", "closed")
EFFECT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "designed": ("approved", "retired"),
    "approved": ("installed", "retired"),
    "installed": ("retired",),
    "retired": (),
}


def _day(value: str, field: str) -> str:
    return parse_date(value, field).isoformat()


# -------------------------------------------------------------- certificates


def _certificate_view(conn: sqlite3.Connection, certificate_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, p.code AS person_code, p.name AS person_name
          FROM fx_certificates c
          JOIN people p ON p.id = c.person_id
         WHERE c.id = ?
        """,
        (certificate_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"certificate #{certificate_id} does not exist", code="certificate_not_found"
        )
    return view


def add_certificate(
    conn: sqlite3.Connection,
    actor: str,
    *,
    person_code: str,
    kind: str,
    certificate_number: str,
    issued_on: str,
    expires_on: str,
) -> dict[str, Any]:
    """Record an operator certificate with its expiry."""
    with mutate(conn):
        person = people.get_person(conn, person_code)
        if person["status"] != "active":
            raise StateError(f"{person['code']} is inactive", code="person_inactive")
        kind = _choice(kind, CERT_KINDS, "kind")
        issued, expires = _day(issued_on, "issued_on"), _day(expires_on, "expires_on")
        if expires <= issued:
            raise ValidationError("expires_on must be after issued_on", code="bad_date_range")
        number = clean_text(certificate_number, "certificate_number", max_length=60)
        if conn.execute(
            "SELECT 1 FROM fx_certificates WHERE certificate_number = ?", (number,)
        ).fetchone():
            raise ConflictError(
                f"certificate {number} is already recorded", code="duplicate_certificate"
            )
        cursor = conn.execute(
            "INSERT INTO fx_certificates (person_id, kind, certificate_number,"
            " issued_on, expires_on) VALUES (?, ?, ?, ?, ?)",
            (person["id"], kind, number, issued, expires),
        )
        certificate_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "fx.certificate_add",
            "fx_certificate",
            certificate_id,
            {"person": person["code"], "kind": kind},
        )
    return _certificate_view(conn, certificate_id)


def _valid_certificate(
    conn: sqlite3.Connection, person_id: int, kind: str, on: str
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM fx_certificates WHERE person_id = ? AND kind = ?"
        " AND issued_on <= ? AND expires_on >= ?"
        " ORDER BY expires_on DESC LIMIT 1",
        (person_id, kind, on, on),
    ).fetchone()
    return row_dict(row)


def list_certificates(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    expiring_before: str | None = None,
) -> list[dict[str, Any]]:
    """List certificates, soonest expiry first."""
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("c.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if expiring_before is not None:
        clauses.append("c.expires_on <= ?")
        params.append(_day(expiring_before, "expiring_before"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT c.id FROM fx_certificates c {where} ORDER BY c.expires_on, c.id", params
    ).fetchall()
    return [_certificate_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- stores


def _store_view(conn: sqlite3.Connection, store_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, v.code AS venue_code,
               (SELECT COALESCE(SUM(b.quantity * b.unit_grams), 0)
                  FROM fx_batches b WHERE b.store_id = s.id) AS stored_grams,
               (SELECT COUNT(*) FROM fx_batches b
                 WHERE b.store_id = s.id AND b.quantity > 0) AS batches
          FROM fx_stores s
          JOIN venues v ON v.id = s.venue_id
         WHERE s.id = ?
        """,
        (store_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fx store #{store_id} does not exist", code="store_not_found")
    view["headroom_grams"] = int(view["licence_limit_grams"]) - int(view["stored_grams"])
    return view


def get_store(conn: sqlite3.Connection, venue_code: str, store_code: str) -> dict[str, Any]:
    """Fetch one licensed store by venue + code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM fx_stores WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(store_code, "store code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"fx store {store_code} does not exist at {venue['code']}", code="store_not_found"
        )
    return _store_view(conn, int(row["id"]))


def add_store(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    licence_limit_grams: int,
    licence_reference: str = "",
) -> dict[str, Any]:
    """Register a licensed effects store with its weight limit."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        code = clean_code(code, "store code")
        licence_limit_grams = bounded_int(
            licence_limit_grams, "licence_limit_grams", minimum=1, maximum=10_000_000
        )
        if conn.execute(
            "SELECT 1 FROM fx_stores WHERE venue_id = ? AND code = ?", (venue["id"], code)
        ).fetchone():
            raise ConflictError(
                f"store {code} already exists at {venue['code']}", code="duplicate_store"
            )
        cursor = conn.execute(
            "INSERT INTO fx_stores (venue_id, code, name, licence_limit_grams,"
            " licence_reference) VALUES (?, ?, ?, ?, ?)",
            (
                venue["id"],
                code,
                clean_text(name, "name"),
                licence_limit_grams,
                clean_text(licence_reference, "licence_reference", max_length=80, allow_empty=True),
            ),
        )
        store_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "fx.store_add", "fx_store", store_id, {"code": code})
    return _store_view(conn, store_id)


def set_store_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, store_code: str, *, status: str
) -> dict[str, Any]:
    """Suspend or close a store; closing needs it empty first."""
    status = _choice(status, STORE_STATUSES, "status")
    with mutate(conn):
        store = get_store(conn, venue_code, store_code)
        if store["status"] == status:
            raise StateError(f"store {store['code']} is already {status}", code="bad_transition")
        if status == "closed" and int(store["stored_grams"]) > 0:
            raise StateError(
                f"store {store['code']} still holds {store['stored_grams']}g of consumables",
                code="store_not_empty",
            )
        conn.execute("UPDATE fx_stores SET status = ? WHERE id = ?", (status, store["id"]))
        audit.record(
            conn, actor, "fx.store_status", "fx_store", int(store["id"]), {"status": status}
        )
    return _store_view(conn, int(store["id"]))


def list_stores(conn: sqlite3.Connection, *, venue_code: str | None = None) -> list[dict[str, Any]]:
    """List licensed stores with their current load."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("s.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT s.id FROM fx_stores s {where} ORDER BY s.code", params).fetchall()
    return [_store_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- effects


def _effect_view(conn: sqlite3.Connection, effect_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT e.*, pr.code AS production_code, pr.title AS production_title,
               ap.code AS approver_code,
               (SELECT COUNT(*) FROM fx_firings f WHERE f.effect_id = e.id) AS firings,
               (SELECT COUNT(*) FROM fx_firings f
                 WHERE f.effect_id = e.id AND f.outcome = 'misfire') AS misfires,
               (SELECT COUNT(*) FROM fx_incidents i
                 JOIN fx_firings f ON f.id = i.firing_id
                 WHERE f.effect_id = e.id AND i.resolved_on IS NULL) AS open_incidents,
               (SELECT COALESCE(SUM(b.quantity), 0) FROM fx_batches b
                 WHERE b.effect_id = e.id) AS units_in_stock
          FROM fx_effects e
          JOIN productions pr ON pr.id = e.production_id
          LEFT JOIN people ap ON ap.id = e.approver_person_id
         WHERE e.id = ?
        """,
        (effect_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fx effect #{effect_id} does not exist", code="effect_not_found")
    view["certificate_kind"] = CERT_FOR_KIND[str(view["kind"])]
    return view


def get_effect(conn: sqlite3.Connection, production_code: str, effect_code: str) -> dict[str, Any]:
    """Fetch one effect by production + code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM fx_effects WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(effect_code, "effect code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"effect {effect_code} does not exist on {production['code']}",
            code="effect_not_found",
        )
    return _effect_view(conn, int(row["id"]))


def add_effect(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    name: str,
    kind: str,
    cue_reference: str = "",
    device_count: int = 1,
    notes: str = "",
) -> dict[str, Any]:
    """Design an effect for a production (approval comes later)."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "effect code")
        kind = _choice(kind, EFFECT_KINDS, "kind")
        device_count = bounded_int(device_count, "device_count", minimum=1, maximum=500)
        if conn.execute(
            "SELECT 1 FROM fx_effects WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"effect {code} already exists on {production['code']}", code="duplicate_effect"
            )
        cursor = conn.execute(
            "INSERT INTO fx_effects (production_id, code, name, kind,"
            " cue_reference, device_count, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                code,
                clean_text(name, "name"),
                kind,
                clean_text(cue_reference, "cue_reference", max_length=60, allow_empty=True),
                device_count,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        effect_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "fx.effect_add",
            "fx_effect",
            effect_id,
            {"code": code, "kind": kind, "production": production["code"]},
        )
    return _effect_view(conn, effect_id)


def approve_effect(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    effect_code: str,
    *,
    approver_code: str,
    approved_on: str,
    conditions: str = "",
) -> dict[str, Any]:
    """Risk-sign-off an effect so it may be installed."""
    with mutate(conn):
        effect = get_effect(conn, production_code, effect_code)
        if effect["status"] != "designed":
            raise StateError(
                f"effect {effect['code']} is {effect['status']}; only designed approves",
                code="bad_transition",
            )
        approver = people.get_person(conn, approver_code)
        if approver["status"] != "active":
            raise StateError(f"{approver['code']} is inactive", code="person_inactive")
        conn.execute(
            "UPDATE fx_effects SET status = 'approved', approver_person_id = ?,"
            " approved_on = ?, conditions = ? WHERE id = ?",
            (
                approver["id"],
                _day(approved_on, "approved_on"),
                clean_text(conditions, "conditions", max_length=500, allow_empty=True),
                effect["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "fx.effect_approve",
            "fx_effect",
            int(effect["id"]),
            {"approver": approver["code"]},
        )
    return _effect_view(conn, int(effect["id"]))


def set_effect_status(
    conn: sqlite3.Connection, actor: str, production_code: str, effect_code: str, *, status: str
) -> dict[str, Any]:
    """Install an approved effect, or retire one."""
    status = _choice(status, EFFECT_STATUSES, "status")
    with mutate(conn):
        effect = get_effect(conn, production_code, effect_code)
        if status == "approved":
            raise StateError(
                "approval needs a named approver; use the approve command", code="bad_transition"
            )
        if status not in EFFECT_TRANSITIONS[str(effect["status"])]:
            raise StateError(
                f"effect {effect['code']} is {effect['status']}; it cannot become {status}",
                code="bad_transition",
            )
        if status == "retired" and int(effect["open_incidents"]) > 0:
            raise StateError(
                f"effect {effect['code']} has {effect['open_incidents']} open incident(s)",
                code="incident_open",
            )
        conn.execute("UPDATE fx_effects SET status = ? WHERE id = ?", (status, effect["id"]))
        audit.record(
            conn, actor, "fx.effect_status", "fx_effect", int(effect["id"]), {"status": status}
        )
    return _effect_view(conn, int(effect["id"]))


def list_effects(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List effects by production then code."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("e.status = ?")
        params.append(_choice(status, EFFECT_STATUSES, "status"))
    if kind is not None:
        clauses.append("e.kind = ?")
        params.append(_choice(kind, EFFECT_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT e.id FROM fx_effects e
          JOIN productions pr ON pr.id = e.production_id {where}
         ORDER BY pr.code, e.code
        """,
        params,
    ).fetchall()
    return [_effect_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- batches


def _batch_view(conn: sqlite3.Connection, batch_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT b.*, e.code AS effect_code, pr.code AS production_code,
               s.code AS store_code, v.code AS venue_code
          FROM fx_batches b
          JOIN fx_effects e ON e.id = b.effect_id
          JOIN productions pr ON pr.id = e.production_id
          JOIN fx_stores s ON s.id = b.store_id
          JOIN venues v ON v.id = s.venue_id
         WHERE b.id = ?
        """,
        (batch_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fx batch #{batch_id} does not exist", code="batch_not_found")
    view["total_grams"] = int(view["quantity"]) * int(view["unit_grams"])
    return view


def add_batch(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    effect_code: str,
    *,
    venue_code: str,
    store_code: str,
    batch_code: str,
    quantity: int,
    unit_grams: int,
    received_on: str,
    expires_on: str,
) -> dict[str, Any]:
    """Receive consumables into a licensed store, within its limit."""
    with mutate(conn):
        effect = get_effect(conn, production_code, effect_code)
        if effect["status"] == "retired":
            raise StateError(f"effect {effect['code']} is retired", code="effect_closed")
        store = get_store(conn, venue_code, store_code)
        if store["status"] != "active":
            raise StateError(f"store {store['code']} is {store['status']}", code="store_not_active")
        quantity = bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
        unit_grams = bounded_int(unit_grams, "unit_grams", minimum=0, maximum=100_000)
        received, expires = _day(received_on, "received_on"), _day(expires_on, "expires_on")
        if expires <= received:
            raise ValidationError("expires_on must be after received_on", code="bad_date_range")
        incoming = quantity * unit_grams
        if int(store["stored_grams"]) + incoming > int(store["licence_limit_grams"]):
            raise ConflictError(
                f"store {store['code']} licence allows {store['licence_limit_grams']}g;"
                f" it holds {store['stored_grams']}g and this batch adds {incoming}g",
                code="store_over_licence",
            )
        cursor = conn.execute(
            "INSERT INTO fx_batches (effect_id, store_id, batch_code, quantity,"
            " unit_grams, received_on, expires_on) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                effect["id"],
                store["id"],
                clean_code(batch_code, "batch code"),
                quantity,
                unit_grams,
                received,
                expires,
            ),
        )
        batch_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "fx.batch_add",
            "fx_batch",
            batch_id,
            {"quantity": quantity, "store": store["code"]},
        )
    return _batch_view(conn, batch_id)


def list_batches(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    expiring_before: str | None = None,
    in_stock_only: bool = False,
) -> list[dict[str, Any]]:
    """List consumable batches, soonest expiry first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if expiring_before is not None:
        clauses.append("b.expires_on <= ?")
        params.append(_day(expiring_before, "expiring_before"))
    if in_stock_only:
        clauses.append("b.quantity > 0")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT b.id FROM fx_batches b
          JOIN fx_effects e ON e.id = b.effect_id {where}
         ORDER BY b.expires_on, b.id
        """,
        params,
    ).fetchall()
    return [_batch_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- firings


def _firing_view(conn: sqlite3.Connection, firing_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.*, e.code AS effect_code, e.kind AS effect_kind,
               pr.code AS production_code, p.code AS operator_code,
               pf.starts_at AS performance_starts_at,
               b.batch_code,
               (SELECT COUNT(*) FROM fx_incidents i
                 WHERE i.firing_id = f.id AND i.resolved_on IS NULL) AS open_incidents
          FROM fx_firings f
          JOIN fx_effects e ON e.id = f.effect_id
          JOIN productions pr ON pr.id = e.production_id
          JOIN people p ON p.id = f.operator_person_id
          JOIN performances pf ON pf.id = f.performance_id
          LEFT JOIN fx_batches b ON b.id = f.batch_id
         WHERE f.id = ?
        """,
        (firing_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fx firing #{firing_id} does not exist", code="firing_not_found")
    return view


def log_firing(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    effect_code: str,
    *,
    performance_id: int,
    operator_code: str,
    outcome: str,
    fired_at: str,
    batch_id: int | None = None,
    units_used: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Log one effect at one performance, with every gate checked.

    The effect must be installed, the performance must belong to the
    same production, the operator must hold a current certificate
    for the effect family, no incident may be open on the effect,
    and any consumables come from an unexpired batch with stock.
    A misfire opens an incident automatically.
    """
    with mutate(conn):
        effect = get_effect(conn, production_code, effect_code)
        if effect["status"] != "installed":
            raise StateError(
                f"effect {effect['code']} is {effect['status']}; only installed effects fire",
                code="effect_not_installed",
            )
        if int(effect["open_incidents"]) > 0:
            raise StateError(
                f"effect {effect['code']} has {effect['open_incidents']} open incident(s);"
                " resolve them before firing again",
                code="incident_open",
            )
        outcome = _choice(outcome, FIRING_OUTCOMES, "outcome")
        performance = conn.execute(
            "SELECT id, production_id, starts_at, status FROM performances WHERE id = ?",
            (performance_id,),
        ).fetchone()
        if performance is None:
            raise NotFoundError(
                f"performance #{performance_id} does not exist", code="performance_not_found"
            )
        if int(performance["production_id"]) != int(effect["production_id"]):
            raise ValidationError(
                "the performance belongs to a different production", code="performance_mismatch"
            )
        if performance["status"] in ("cancelled", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_final",
            )
        operator = people.get_person(conn, operator_code)
        if operator["status"] != "active":
            raise StateError(f"{operator['code']} is inactive", code="person_inactive")
        fired = parse_datetime(fired_at, "fired_at")
        cert_kind = CERT_FOR_KIND[str(effect["kind"])]
        if (
            _valid_certificate(conn, int(operator["id"]), cert_kind, fired.date().isoformat())
            is None
        ):
            raise StateError(
                f"{operator['code']} holds no current {cert_kind} certificate"
                f" for a {effect['kind']} effect",
                code="certificate_missing",
            )
        if conn.execute(
            "SELECT 1 FROM fx_firings WHERE effect_id = ? AND performance_id = ?",
            (effect["id"], performance_id),
        ).fetchone():
            raise ConflictError(
                f"effect {effect['code']} is already logged for performance #{performance_id}",
                code="firing_already_logged",
            )
        units_used = bounded_int(units_used, "units_used", minimum=0, maximum=100_000)
        batch = None
        if units_used > 0:
            if batch_id is None:
                raise ValidationError(
                    "units_used needs a batch to draw from", code="batch_required"
                )
            batch = _batch_view(conn, batch_id)
            if int(batch["effect_id"]) != int(effect["id"]):
                raise ValidationError(
                    "that batch belongs to a different effect", code="batch_mismatch"
                )
            if str(batch["expires_on"]) < fired.date().isoformat():
                raise StateError(
                    f"batch {batch['batch_code']} expired {batch['expires_on']}",
                    code="batch_expired",
                )
            if int(batch["quantity"]) < units_used:
                raise ConflictError(
                    f"batch {batch['batch_code']} holds {batch['quantity']} unit(s),"
                    f" not {units_used}",
                    code="batch_short",
                )
        elif batch_id is not None:
            batch = _batch_view(conn, batch_id)
        cursor = conn.execute(
            "INSERT INTO fx_firings (effect_id, performance_id, operator_person_id,"
            " batch_id, units_used, outcome, fired_at, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                effect["id"],
                performance_id,
                operator["id"],
                batch_id,
                units_used,
                outcome,
                format_datetime(fired),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        firing_id = int(cursor.lastrowid or 0)
        if units_used > 0:
            conn.execute(
                "UPDATE fx_batches SET quantity = quantity - ? WHERE id = ?",
                (units_used, batch_id),
            )
        incident_id = None
        if outcome == "misfire":
            cursor = conn.execute(
                "INSERT INTO fx_incidents (firing_id, severity, description, reported_on)"
                " VALUES (?, 'high', ?, ?)",
                (
                    firing_id,
                    clean_text(notes, "notes", max_length=500, allow_empty=True)
                    or f"misfire of {effect['code']} at performance #{performance_id}",
                    fired.date().isoformat(),
                ),
            )
            incident_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "fx.firing_log",
            "fx_firing",
            firing_id,
            {"effect": effect["code"], "outcome": outcome, "incident_id": incident_id},
        )
    result = _firing_view(conn, firing_id)
    result["incident_id"] = incident_id
    return result


def list_firings(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    outcome: str | None = None,
) -> list[dict[str, Any]]:
    """List firing log entries, most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("e.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if outcome is not None:
        clauses.append("f.outcome = ?")
        params.append(_choice(outcome, FIRING_OUTCOMES, "outcome"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT f.id FROM fx_firings f
          JOIN fx_effects e ON e.id = f.effect_id {where}
         ORDER BY f.fired_at DESC, f.id DESC
        """,
        params,
    ).fetchall()
    return [_firing_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- incidents


def _incident_view(conn: sqlite3.Connection, incident_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT i.*, e.code AS effect_code, pr.code AS production_code,
               f.outcome, f.fired_at
          FROM fx_incidents i
          JOIN fx_firings f ON f.id = i.firing_id
          JOIN fx_effects e ON e.id = f.effect_id
          JOIN productions pr ON pr.id = e.production_id
         WHERE i.id = ?
        """,
        (incident_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"fx incident #{incident_id} does not exist", code="incident_not_found")
    return view


def report_incident(
    conn: sqlite3.Connection,
    actor: str,
    firing_id: int,
    *,
    severity: str,
    description: str,
    reported_on: str,
) -> dict[str, Any]:
    """Open an incident against a firing (misfires open their own)."""
    with mutate(conn):
        firing = _firing_view(conn, firing_id)
        severity = _choice(severity, INCIDENT_SEVERITIES, "severity")
        cursor = conn.execute(
            "INSERT INTO fx_incidents (firing_id, severity, description, reported_on)"
            " VALUES (?, ?, ?, ?)",
            (
                firing_id,
                severity,
                clean_text(description, "description", max_length=1000),
                _day(reported_on, "reported_on"),
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "fx.incident_report",
            "fx_incident",
            incident_id,
            {"effect": firing["effect_code"], "severity": severity},
        )
    return _incident_view(conn, incident_id)


def resolve_incident(
    conn: sqlite3.Connection, actor: str, incident_id: int, *, resolved_on: str, resolution: str
) -> dict[str, Any]:
    """Resolve an incident in writing, unblocking the effect."""
    with mutate(conn):
        incident = _incident_view(conn, incident_id)
        if incident["resolved_on"] is not None:
            raise StateError(f"incident #{incident_id} is already resolved", code="bad_transition")
        day = _day(resolved_on, "resolved_on")
        if day < str(incident["reported_on"]):
            raise ValidationError("resolution cannot predate the report", code="bad_time")
        conn.execute(
            "UPDATE fx_incidents SET resolved_on = ?, resolution = ? WHERE id = ?",
            (day, clean_text(resolution, "resolution", max_length=1000), incident_id),
        )
        audit.record(conn, actor, "fx.incident_resolve", "fx_incident", incident_id, {})
    return _incident_view(conn, incident_id)


def list_incidents(conn: sqlite3.Connection, *, open_only: bool = False) -> list[dict[str, Any]]:
    """List incidents, open ones first."""
    where = "WHERE i.resolved_on IS NULL" if open_only else ""
    rows = conn.execute(
        f"""
        SELECT i.id FROM fx_incidents i {where}
         ORDER BY i.resolved_on IS NOT NULL, i.reported_on, i.id
        """
    ).fetchall()
    return [_incident_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def production_plan(
    conn: sqlite3.Connection, production_code: str, *, as_of: str
) -> dict[str, Any]:
    """A production's effects plan: gates, stock, incidents, certs."""
    production = productions.get_production(conn, production_code)
    day = _day(as_of, "as_of")
    effects = list_effects(conn, production_code=production_code)
    operators = rows_list(
        conn.execute(
            """
            SELECT DISTINCT p.id, p.code FROM people p
              JOIN fx_certificates c ON c.person_id = p.id
             WHERE p.status = 'active'
               AND c.issued_on <= ? AND c.expires_on >= ?
             ORDER BY p.code
            """,
            (day, day),
        ).fetchall()
    )
    certified_kinds: dict[str, list[str]] = {}
    for operator in operators:
        kinds = rows_list(
            conn.execute(
                "SELECT DISTINCT kind FROM fx_certificates"
                " WHERE person_id = ? AND issued_on <= ? AND expires_on >= ?",
                (operator["id"], day, day),
            ).fetchall()
        )
        certified_kinds[str(operator["code"])] = sorted(str(row["kind"]) for row in kinds)
    return {
        "production_code": production["code"],
        "title": production["title"],
        "as_of": day,
        "effects": effects,
        "installed": sum(1 for e in effects if e["status"] == "installed"),
        "open_incidents": sum(int(e["open_incidents"]) for e in effects),
        "misfires": sum(int(e["misfires"]) for e in effects),
        "units_in_stock": sum(int(e["units_in_stock"]) for e in effects),
        "expiring_batches": list_batches(
            conn, production_code=production_code, expiring_before=day, in_stock_only=True
        ),
        "certified_operators": certified_kinds,
    }


def compliance_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Stores against licence, lapsing certificates, open incidents."""
    day = _day(as_of, "as_of")
    stores = list_stores(conn)
    return {
        "as_of": day,
        "stores": stores,
        "stores_over_licence": [
            store["code"] for store in stores if int(store["headroom_grams"]) < 0
        ],
        "certificates_expiring": list_certificates(conn, expiring_before=day),
        "open_incidents": list_incidents(conn, open_only=True),
        "expired_batches_in_stock": list_batches(conn, expiring_before=day, in_stock_only=True),
    }
