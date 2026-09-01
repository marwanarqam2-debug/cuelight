"""Pyrotechnics and stage effects: licences, stock and firing plans.

**Pyrotechnicians** hold a licence of one kind -- trainee, operator
or senior operator -- which caps the hazard class they may fire
(``1.4S`` up to ``1.1G``). **Effect types** carry a hazard class and
a minimum safety distance to the audience, with a floor per class
that no effect may undercut. **Magazines** at a venue hold stock
**lots** of one effect type; each magazine states a capacity per
hazard class and a receipt that would breach it is refused. Lots
expire, and expired stock can never be planned.

A **firing plan** covers one performance and one named
pyrotechnician, who must be active with a licence live on the
performance date. Its **cues** each draw a quantity from one lot at
a stated distance from the audience: the distance must meet the
effect's minimum, the licence must cover the hazard class, the lot
must be live and unexpired on the night, and the quantity must fit
what remains of the lot after every other live plan's reservation.
A second person approves the plan (never its creator), re-checking
every cue. Firing records actuals per cue -- fired, misfired, or
skipped remainder returned to stock. Any misfire quarantines the
whole remaining lot until it is released or disposed of, and every
stock movement lands in an event ledger that the reconciliation
report balances against the shelves.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, venues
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

LICENCE_KINDS = ("trainee", "operator", "senior_operator")
HAZARD_CLASSES = ("1.4S", "1.4G", "1.3G", "1.1G")
HAZARD_RANK = {name: rank for rank, name in enumerate(HAZARD_CLASSES)}
# The most hazardous class each licence kind may fire.
LICENCE_MAX_HAZARD = {"trainee": "1.4S", "operator": "1.4G", "senior_operator": "1.1G"}
# No effect of a class may sit closer to the audience than this.
HAZARD_MIN_DISTANCE_CM = {"1.4S": 100, "1.4G": 300, "1.3G": 800, "1.1G": 2000}
TECHNICIAN_STATUSES = ("active", "suspended", "left")
EFFECT_STATUSES = ("active", "retired")
MAGAZINE_STATUSES = ("active", "closed")
LOT_STATUSES = ("active", "quarantined", "depleted", "disposed")
PLAN_STATUSES = ("draft", "approved", "fired", "cancelled")
CUE_STATUSES = ("planned", "fired", "misfired", "partial", "skipped")


def licence_covers(licence_kind: str, hazard_class: str) -> bool:
    """Whether a licence kind may fire an effect of a hazard class."""
    return HAZARD_RANK[hazard_class] <= HAZARD_RANK[LICENCE_MAX_HAZARD[licence_kind]]


def licence_live_on(technician: dict[str, Any], on: date) -> bool:
    """Whether a licence is in force on a date (expiry day included)."""
    return parse_date(str(technician["licence_expires_on"]), "licence_expires_on") >= on


# ----------------------------------------------------------------- fetchers


def _technician_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM pyrotechnicians WHERE code = ?",
        (clean_code(code, "pyrotechnician code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"pyrotechnician {code} not found", code="technician_not_found")
    return dict(row)


def _effect_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM pyro_effect_types WHERE code = ?",
        (clean_code(code, "effect type code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"effect type {code} not found", code="effect_not_found")
    return dict(row)


def _magazine_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, v.code AS venue_code FROM pyro_magazines m"
        " JOIN venues v ON v.id = m.venue_id WHERE m.code = ?",
        (clean_code(code, "magazine code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"magazine {code} not found", code="magazine_not_found")
    return dict(row)


def _lot_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, m.code AS magazine_code, v.code AS venue_code,"
        " e.code AS effect_code, e.name AS effect_name, e.hazard_class,"
        " e.min_distance_cm"
        " FROM pyro_stock_lots l"
        " JOIN pyro_magazines m ON m.id = l.magazine_id"
        " JOIN venues v ON v.id = m.venue_id"
        " JOIN pyro_effect_types e ON e.id = l.effect_type_id"
        " WHERE l.code = ?",
        (clean_code(code, "stock lot code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"stock lot {code} not found", code="lot_not_found")
    return dict(row)


def _plan_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pf.starts_at AS performance_starts_at,"
        " pf.status AS performance_status, pr.code AS production_code,"
        " st.venue_id, v.code AS venue_code,"
        " t.code AS technician_code, t.name AS technician_name,"
        " t.licence_kind, t.licence_expires_on, t.status AS technician_status"
        " FROM pyro_firing_plans p"
        " JOIN performances pf ON pf.id = p.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id"
        " JOIN pyrotechnicians t ON t.id = p.pyrotechnician_id"
        " WHERE p.code = ?",
        (clean_code(code, "firing plan code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"firing plan {code} not found", code="plan_not_found")
    return dict(row)


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT pf.*, pr.code AS production_code, st.venue_id,"
        " v.code AS venue_code FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id WHERE pf.id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} not found", code="performance_not_found"
        )
    return dict(row)


def _event(
    conn: sqlite3.Connection,
    actor: str,
    lot_id: int,
    kind: str,
    quantity: int,
    occurred_on: str,
    *,
    plan_id: int | None = None,
    reason: str = "",
) -> None:
    """Append one stock-ledger row; call inside :func:`mutate`."""
    if quantity <= 0:
        return
    conn.execute(
        "INSERT INTO pyro_stock_events (lot_id, plan_id, kind, quantity,"
        " occurred_on, reason, actor) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (lot_id, plan_id, kind, quantity, occurred_on, reason, actor),
    )


# ------------------------------------------------------------- technicians


def add_technician(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    licence_kind: str,
    licence_number: str,
    licence_expires_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Register one licensed pyrotechnician."""
    actor = require_actor(actor)
    tech_code = clean_code(code, "pyrotechnician code")
    choice(licence_kind, LICENCE_KINDS, "licence_kind")
    number = clean_text(licence_number, "licence_number", max_length=64)
    expires = parse_date(licence_expires_on, "licence_expires_on")
    with mutate(conn):
        if conn.execute("SELECT id FROM pyrotechnicians WHERE code = ?", (tech_code,)).fetchone():
            raise ConflictError(
                f"pyrotechnician {tech_code} already exists", code="technician_exists"
            )
        if conn.execute(
            "SELECT id FROM pyrotechnicians WHERE licence_number = ?", (number,)
        ).fetchone():
            raise ConflictError(
                f"licence number {number} is already registered",
                code="licence_number_exists",
            )
        cursor = conn.execute(
            "INSERT INTO pyrotechnicians (code, name, licence_kind,"
            " licence_number, licence_expires_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                tech_code,
                clean_text(name, "name"),
                licence_kind,
                number,
                expires.isoformat(),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "pyro.technician_add",
            "pyrotechnician",
            int(cursor.lastrowid or 0),
            {"code": tech_code, "licence_kind": licence_kind},
        )
    return get_technician(conn, tech_code)


def get_technician(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """One pyrotechnician with the hazard classes they may fire."""
    technician = _technician_record(conn, code)
    ceiling = HAZARD_RANK[LICENCE_MAX_HAZARD[str(technician["licence_kind"])]]
    technician["may_fire"] = [name for name in HAZARD_CLASSES if HAZARD_RANK[name] <= ceiling]
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        technician["licence_live"] = licence_live_on(technician, on)
        technician["licence_days_left"] = (
            parse_date(str(technician["licence_expires_on"]), "licence_expires_on") - on
        ).days
    return technician


def list_technicians(
    conn: sqlite3.Connection,
    *,
    licence_kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Pyrotechnicians in licence-expiry order, optionally filtered."""
    if licence_kind is not None:
        choice(licence_kind, LICENCE_KINDS, "licence_kind")
    if status is not None:
        choice(status, TECHNICIAN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if licence_kind is not None:
        clauses.append("licence_kind = ?")
        params.append(licence_kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM pyrotechnicians {where}" " ORDER BY licence_expires_on, name, code",
        params,
    ).fetchall()
    return [get_technician(conn, str(row["code"]), as_of=as_of) for row in rows]


def set_technician_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, reason: str = ""
) -> dict[str, Any]:
    """Suspend, reinstate or mark a pyrotechnician as left."""
    actor = require_actor(actor)
    choice(status, TECHNICIAN_STATUSES, "status")
    with mutate(conn):
        technician = _technician_record(conn, code)
        if technician["status"] == "left" and status != "left":
            raise StateError(
                f"{technician['code']} has left; register them afresh to return",
                code="technician_left",
            )
        if status == technician["status"]:
            raise StateError(f"{technician['code']} is already {status}", code="no_transition")
        clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
        if status in ("suspended", "left") and not clean_reason:
            raise ValidationError(
                f"marking a pyrotechnician {status} needs a reason", code="reason_required"
            )
        conn.execute(
            "UPDATE pyrotechnicians SET status = ?, status_reason = ? WHERE id = ?",
            (status, clean_reason if status != "active" else "", technician["id"]),
        )
        audit.record(
            conn,
            actor,
            "pyro.technician_status",
            "pyrotechnician",
            int(technician["id"]),
            {"code": technician["code"], "from": technician["status"], "to": status},
        )
    return get_technician(conn, code)


def renew_licence(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    licence_expires_on: str,
    licence_number: str | None = None,
    licence_kind: str | None = None,
) -> dict[str, Any]:
    """Renew (and optionally upgrade) a pyrotechnician's licence."""
    actor = require_actor(actor)
    expires = parse_date(licence_expires_on, "licence_expires_on")
    if licence_kind is not None:
        choice(licence_kind, LICENCE_KINDS, "licence_kind")
    with mutate(conn):
        technician = _technician_record(conn, code)
        if technician["status"] == "left":
            raise StateError(f"{technician['code']} has left", code="technician_left")
        if expires <= parse_date(str(technician["licence_expires_on"]), "licence_expires_on"):
            raise ValidationError(
                "a renewal must extend the licence expiry", code="bad_renewal_date"
            )
        number = (
            clean_text(licence_number, "licence_number", max_length=64)
            if licence_number is not None
            else str(technician["licence_number"])
        )
        kind = licence_kind or str(technician["licence_kind"])
        clash = conn.execute(
            "SELECT code FROM pyrotechnicians WHERE licence_number = ? AND id != ?",
            (number, technician["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"licence number {number} belongs to {clash['code']}",
                code="licence_number_exists",
            )
        conn.execute(
            "UPDATE pyrotechnicians SET licence_expires_on = ?,"
            " licence_number = ?, licence_kind = ? WHERE id = ?",
            (expires.isoformat(), number, kind, technician["id"]),
        )
        audit.record(
            conn,
            actor,
            "pyro.technician_renew",
            "pyrotechnician",
            int(technician["id"]),
            {"code": technician["code"], "expires_on": expires.isoformat(), "kind": kind},
        )
    return get_technician(conn, code)


# ------------------------------------------------------------------ effects


def add_effect_type(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    hazard_class: str,
    min_distance_cm: int,
    unit_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Define one effect type; its distance may not undercut the class floor."""
    actor = require_actor(actor)
    effect_code = clean_code(code, "effect type code")
    choice(hazard_class, HAZARD_CLASSES, "hazard_class")
    bounded_int(min_distance_cm, "min_distance_cm", minimum=1, maximum=100_000)
    floor = HAZARD_MIN_DISTANCE_CM[hazard_class]
    if min_distance_cm < floor:
        raise ValidationError(
            f"a {hazard_class} effect needs at least {floor}cm from the audience",
            code="distance_below_floor",
        )
    bounded_cents(unit_cost_cents, "unit_cost_cents")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM pyro_effect_types WHERE code = ?", (effect_code,)
        ).fetchone():
            raise ConflictError(f"effect type {effect_code} already exists", code="effect_exists")
        cursor = conn.execute(
            "INSERT INTO pyro_effect_types (code, name, hazard_class,"
            " min_distance_cm, unit_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                effect_code,
                clean_text(name, "name"),
                hazard_class,
                min_distance_cm,
                unit_cost_cents,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "pyro.effect_add",
            "pyro_effect_type",
            int(cursor.lastrowid or 0),
            {"code": effect_code, "hazard_class": hazard_class},
        )
    return get_effect_type(conn, effect_code)


def get_effect_type(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One effect type with its stock position across lots."""
    effect = _effect_record(conn, code)
    row = conn.execute(
        "SELECT COALESCE(SUM(quantity_on_hand), 0) AS on_hand,"
        " COALESCE(SUM(quantity_quarantined), 0) AS quarantined,"
        " COUNT(*) AS lots FROM pyro_stock_lots WHERE effect_type_id = ?",
        (effect["id"],),
    ).fetchone()
    effect["stock_on_hand"] = int(row["on_hand"])
    effect["stock_quarantined"] = int(row["quarantined"])
    effect["lots"] = int(row["lots"])
    effect["stock_value_cents"] = effect["stock_on_hand"] * int(effect["unit_cost_cents"])
    return effect


def list_effect_types(
    conn: sqlite3.Connection,
    *,
    hazard_class: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Effect types by hazard class then name, optionally filtered."""
    if hazard_class is not None:
        choice(hazard_class, HAZARD_CLASSES, "hazard_class")
    if status is not None:
        choice(status, EFFECT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if hazard_class is not None:
        clauses.append("hazard_class = ?")
        params.append(hazard_class)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM pyro_effect_types {where} ORDER BY name, code", params
    ).fetchall()
    effects = [get_effect_type(conn, str(row["code"])) for row in rows]
    effects.sort(key=lambda item: (HAZARD_RANK[str(item["hazard_class"])], str(item["name"])))
    return effects


def set_effect_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Retire an effect type, or return it to the catalogue."""
    actor = require_actor(actor)
    choice(status, EFFECT_STATUSES, "status")
    with mutate(conn):
        effect = _effect_record(conn, code)
        if status == effect["status"]:
            raise StateError(f"effect {effect['code']} is already {status}", code="no_transition")
        if status == "retired":
            planned = conn.execute(
                "SELECT COUNT(*) AS n FROM pyro_firing_cues c"
                " JOIN pyro_firing_plans p ON p.id = c.plan_id"
                " WHERE c.effect_type_id = ? AND p.status IN ('draft', 'approved')",
                (effect["id"],),
            ).fetchone()
            if int(planned["n"]) > 0:
                raise StateError(
                    f"effect {effect['code']} is on {planned['n']} live cue(s)",
                    code="effect_in_use",
                )
        conn.execute("UPDATE pyro_effect_types SET status = ? WHERE id = ?", (status, effect["id"]))
        audit.record(
            conn,
            actor,
            "pyro.effect_status",
            "pyro_effect_type",
            int(effect["id"]),
            {"code": effect["code"], "to": status},
        )
    return get_effect_type(conn, code)


# ---------------------------------------------------------------- magazines


def add_magazine(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    venue_code: str,
    name: str,
    capacities: dict[str, int],
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Open a storage magazine with a capacity per hazard class."""
    actor = require_actor(actor)
    magazine_code = clean_code(code, "magazine code")
    if not capacities:
        raise ValidationError("a magazine needs at least one hazard capacity", code="no_capacities")
    for hazard, capacity in capacities.items():
        choice(hazard, HAZARD_CLASSES, "hazard_class")
        bounded_int(capacity, f"{hazard} capacity", minimum=1, maximum=1_000_000)
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if conn.execute(
            "SELECT id FROM pyro_magazines WHERE code = ?", (magazine_code,)
        ).fetchone():
            raise ConflictError(f"magazine {magazine_code} already exists", code="magazine_exists")
        cursor = conn.execute(
            "INSERT INTO pyro_magazines (code, venue_id, name, location, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                magazine_code,
                venue["id"],
                clean_text(name, "name"),
                clean_text(location, "location", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        magazine_id = int(cursor.lastrowid or 0)
        for hazard in HAZARD_CLASSES:
            if hazard in capacities:
                conn.execute(
                    "INSERT INTO pyro_magazine_capacities"
                    " (magazine_id, hazard_class, capacity_units) VALUES (?, ?, ?)",
                    (magazine_id, hazard, capacities[hazard]),
                )
        audit.record(
            conn,
            actor,
            "pyro.magazine_add",
            "pyro_magazine",
            magazine_id,
            {"code": magazine_code, "venue": venue["code"], "capacities": capacities},
        )
    return get_magazine(conn, magazine_code)


def _magazine_load(conn: sqlite3.Connection, magazine_id: int) -> dict[str, dict[str, int]]:
    capacity = {
        str(row["hazard_class"]): int(row["capacity_units"])
        for row in conn.execute(
            "SELECT hazard_class, capacity_units FROM pyro_magazine_capacities"
            " WHERE magazine_id = ?",
            (magazine_id,),
        ).fetchall()
    }
    held = {
        str(row["hazard_class"]): int(row["held"])
        for row in conn.execute(
            "SELECT e.hazard_class,"
            " SUM(l.quantity_on_hand + l.quantity_quarantined) AS held"
            " FROM pyro_stock_lots l"
            " JOIN pyro_effect_types e ON e.id = l.effect_type_id"
            " WHERE l.magazine_id = ? GROUP BY e.hazard_class",
            (magazine_id,),
        ).fetchall()
    }
    return {
        hazard: {
            "capacity": capacity.get(hazard, 0),
            "held": held.get(hazard, 0),
            "headroom": capacity.get(hazard, 0) - held.get(hazard, 0),
        }
        for hazard in HAZARD_CLASSES
        if hazard in capacity or hazard in held
    }


def get_magazine(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One magazine with its load against capacity per hazard class."""
    magazine = _magazine_record(conn, code)
    magazine["load"] = _magazine_load(conn, int(magazine["id"]))
    magazine["full"] = any(bucket["headroom"] <= 0 for bucket in magazine["load"].values())
    return magazine


def list_magazines(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Magazines in venue/code order, optionally filtered."""
    if status is not None:
        choice(status, MAGAZINE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM pyro_magazines {where} ORDER BY code", params).fetchall()
    return [get_magazine(conn, str(row["code"])) for row in rows]


def set_magazine_capacity(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    hazard_class: str,
    capacity_units: int,
) -> dict[str, Any]:
    """Set one hazard-class capacity, never below what is already held."""
    actor = require_actor(actor)
    choice(hazard_class, HAZARD_CLASSES, "hazard_class")
    bounded_int(capacity_units, "capacity_units", minimum=1, maximum=1_000_000)
    with mutate(conn):
        magazine = _magazine_record(conn, code)
        held = _magazine_load(conn, int(magazine["id"])).get(hazard_class, {}).get("held", 0)
        if capacity_units < held:
            raise ConflictError(
                f"magazine {magazine['code']} already holds {held} {hazard_class} unit(s)",
                code="capacity_below_held",
            )
        conn.execute(
            "INSERT INTO pyro_magazine_capacities"
            " (magazine_id, hazard_class, capacity_units) VALUES (?, ?, ?)"
            " ON CONFLICT (magazine_id, hazard_class)"
            " DO UPDATE SET capacity_units = excluded.capacity_units",
            (magazine["id"], hazard_class, capacity_units),
        )
        audit.record(
            conn,
            actor,
            "pyro.magazine_capacity",
            "pyro_magazine",
            int(magazine["id"]),
            {"code": magazine["code"], "hazard_class": hazard_class, "capacity": capacity_units},
        )
    return get_magazine(conn, code)


def close_magazine(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Close an empty magazine; stock must leave first."""
    actor = require_actor(actor)
    with mutate(conn):
        magazine = _magazine_record(conn, code)
        if magazine["status"] == "closed":
            raise StateError(
                f"magazine {magazine['code']} is closed", code="bad_magazine_transition"
            )
        held = sum(bucket["held"] for bucket in _magazine_load(conn, int(magazine["id"])).values())
        if held > 0:
            raise StateError(
                f"magazine {magazine['code']} still holds {held} unit(s)",
                code="magazine_not_empty",
            )
        conn.execute("UPDATE pyro_magazines SET status = 'closed' WHERE id = ?", (magazine["id"],))
        audit.record(
            conn,
            actor,
            "pyro.magazine_close",
            "pyro_magazine",
            int(magazine["id"]),
            {"code": magazine["code"]},
        )
    return get_magazine(conn, code)


# --------------------------------------------------------------------- lots


def receive_lot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    magazine_code: str,
    effect_code: str,
    quantity: int,
    received_on: str,
    expires_on: str,
    supplier: str = "",
    unit_cost_cents: int | None = None,
) -> dict[str, Any]:
    """Receive one stock lot into a magazine, checking hazard capacity."""
    actor = require_actor(actor)
    lot_code = clean_code(code, "stock lot code")
    bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
    received = parse_date(received_on, "received_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= received:
        raise ValidationError("a lot must expire after it is received", code="bad_lot_dates")
    with mutate(conn):
        magazine = _magazine_record(conn, magazine_code)
        if magazine["status"] != "active":
            raise StateError(
                f"magazine {magazine['code']} is closed", code="bad_magazine_transition"
            )
        effect = _effect_record(conn, effect_code)
        if effect["status"] != "active":
            raise StateError(f"effect {effect['code']} is retired", code="effect_retired")
        cost = (
            int(effect["unit_cost_cents"])
            if unit_cost_cents is None
            else bounded_cents(unit_cost_cents, "unit_cost_cents")
        )
        if conn.execute("SELECT id FROM pyro_stock_lots WHERE code = ?", (lot_code,)).fetchone():
            raise ConflictError(f"stock lot {lot_code} already exists", code="lot_exists")
        bucket = _magazine_load(conn, int(magazine["id"])).get(str(effect["hazard_class"]))
        if bucket is None or bucket["capacity"] == 0:
            raise ConflictError(
                f"magazine {magazine['code']} takes no {effect['hazard_class']} stock",
                code="hazard_not_stored",
            )
        if quantity > bucket["headroom"]:
            raise ConflictError(
                f"magazine {magazine['code']} has room for {bucket['headroom']}"
                f" more {effect['hazard_class']} unit(s), not {quantity}",
                code="magazine_full",
            )
        cursor = conn.execute(
            "INSERT INTO pyro_stock_lots (code, magazine_id, effect_type_id,"
            " quantity_received, quantity_on_hand, received_on, expires_on,"
            " supplier, unit_cost_cents) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lot_code,
                magazine["id"],
                effect["id"],
                quantity,
                quantity,
                received.isoformat(),
                expires.isoformat(),
                clean_text(supplier, "supplier", allow_empty=True),
                cost,
            ),
        )
        lot_id = int(cursor.lastrowid or 0)
        _event(conn, actor, lot_id, "receipt", quantity, received.isoformat())
        audit.record(
            conn,
            actor,
            "pyro.lot_receive",
            "pyro_stock_lot",
            lot_id,
            {
                "code": lot_code,
                "magazine": magazine["code"],
                "effect": effect["code"],
                "quantity": quantity,
            },
        )
    return get_lot(conn, lot_code)


def _reserved(conn: sqlite3.Connection, lot_id: int, *, exclude_plan_id: int = 0) -> int:
    """Units of a lot promised to live (draft/approved) firing plans."""
    row = conn.execute(
        "SELECT COALESCE(SUM(c.quantity), 0) AS n FROM pyro_firing_cues c"
        " JOIN pyro_firing_plans p ON p.id = c.plan_id"
        " WHERE c.lot_id = ? AND p.status IN ('draft', 'approved')"
        " AND p.id != ?",
        (lot_id, exclude_plan_id),
    ).fetchone()
    return int(row["n"])


def get_lot(conn: sqlite3.Connection, code: str, *, as_of: str | None = None) -> dict[str, Any]:
    """One stock lot with reservations and shelf value."""
    lot = _lot_record(conn, code)
    lot["reserved"] = _reserved(conn, int(lot["id"]))
    lot["available"] = max(0, int(lot["quantity_on_hand"]) - lot["reserved"])
    lot["value_cents"] = int(lot["quantity_on_hand"]) * int(lot["unit_cost_cents"])
    lot["quarantined_value_cents"] = int(lot["quantity_quarantined"]) * int(lot["unit_cost_cents"])
    if as_of is not None:
        on = parse_date(as_of, "as_of")
        expires = parse_date(str(lot["expires_on"]), "expires_on")
        lot["expired"] = expires < on
        lot["days_left"] = (expires - on).days
    return lot


def list_lots(
    conn: sqlite3.Connection,
    *,
    magazine_code: str | None = None,
    effect_code: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Stock lots in expiry order (FEFO), optionally filtered."""
    if status is not None:
        choice(status, LOT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if magazine_code is not None:
        clauses.append("l.magazine_id = ?")
        params.append(_magazine_record(conn, magazine_code)["id"])
    if effect_code is not None:
        clauses.append("l.effect_type_id = ?")
        params.append(_effect_record(conn, effect_code)["id"])
    if status is not None:
        clauses.append("l.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT l.code FROM pyro_stock_lots l {where}" " ORDER BY l.expires_on, l.code",
        params,
    ).fetchall()
    return [get_lot(conn, str(row["code"]), as_of=as_of) for row in rows]


def quarantine_lot(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, reason: str
) -> dict[str, Any]:
    """Quarantine everything on hand in a lot (damage, doubt, recall)."""
    actor = require_actor(actor)
    day = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        lot = _lot_record(conn, code)
        if lot["status"] != "active" or int(lot["quantity_on_hand"]) == 0:
            raise StateError(
                f"lot {lot['code']} is {lot['status']} with"
                f" {lot['quantity_on_hand']} on hand; nothing to quarantine",
                code="bad_lot_transition",
            )
        if _reserved(conn, int(lot["id"])) > 0:
            raise StateError(
                f"lot {lot['code']} is promised to a live firing plan",
                code="lot_reserved",
            )
        moved = int(lot["quantity_on_hand"])
        conn.execute(
            "UPDATE pyro_stock_lots SET quantity_on_hand = 0,"
            " quantity_quarantined = quantity_quarantined + ?,"
            " status = 'quarantined', quarantine_reason = ? WHERE id = ?",
            (moved, clean_reason, lot["id"]),
        )
        _event(
            conn, actor, int(lot["id"]), "quarantine", moved, day.isoformat(), reason=clean_reason
        )
        audit.record(
            conn,
            actor,
            "pyro.lot_quarantine",
            "pyro_stock_lot",
            int(lot["id"]),
            {"code": lot["code"], "quantity": moved, "reason": clean_reason},
        )
    return get_lot(conn, code)


def release_lot(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Release a quarantined lot back to usable stock after inspection."""
    actor = require_actor(actor)
    day = parse_date(on, "on")
    clean_note = clean_text(note, "note", max_length=500)
    with mutate(conn):
        lot = _lot_record(conn, code)
        if lot["status"] != "quarantined":
            raise StateError(
                f"lot {lot['code']} is {lot['status']}, not quarantined", code="bad_lot_transition"
            )
        if parse_date(str(lot["expires_on"]), "expires_on") < day:
            raise ConflictError(
                f"lot {lot['code']} expired {lot['expires_on']}; dispose of it instead",
                code="lot_expired",
            )
        moved = int(lot["quantity_quarantined"])
        conn.execute(
            "UPDATE pyro_stock_lots SET quantity_on_hand = quantity_on_hand + ?,"
            " quantity_quarantined = 0, status = 'active',"
            " quarantine_reason = '' WHERE id = ?",
            (moved, lot["id"]),
        )
        _event(conn, actor, int(lot["id"]), "release", moved, day.isoformat(), reason=clean_note)
        audit.record(
            conn,
            actor,
            "pyro.lot_release",
            "pyro_stock_lot",
            int(lot["id"]),
            {"code": lot["code"], "quantity": moved},
        )
    return get_lot(conn, code)


def dispose_lot(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    on: str,
    reason: str,
    quantity: int | None = None,
) -> dict[str, Any]:
    """Dispose of quarantined (or expired on-hand) stock, in whole or part."""
    actor = require_actor(actor)
    day = parse_date(on, "on")
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        lot = _lot_record(conn, code)
        expired = parse_date(str(lot["expires_on"]), "expires_on") < day
        pool = int(lot["quantity_quarantined"])
        if expired:
            pool += int(lot["quantity_on_hand"])
        if pool == 0:
            raise StateError(
                f"lot {lot['code']} has nothing quarantined"
                + ("" if expired else " and is not expired"),
                code="nothing_to_dispose",
            )
        amount = (
            pool
            if quantity is None
            else bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
        )
        if amount > pool:
            raise ConflictError(
                f"lot {lot['code']} has {pool} disposable unit(s), not {amount}",
                code="dispose_too_many",
            )
        if _reserved(conn, int(lot["id"])) > 0 and expired and quantity is None:
            raise StateError(
                f"lot {lot['code']} is promised to a live firing plan",
                code="lot_reserved",
            )
        from_quarantine = min(amount, int(lot["quantity_quarantined"]))
        from_hand = amount - from_quarantine
        conn.execute(
            "UPDATE pyro_stock_lots SET quantity_quarantined ="
            " quantity_quarantined - ?, quantity_on_hand = quantity_on_hand - ?"
            " WHERE id = ?",
            (from_quarantine, from_hand, lot["id"]),
        )
        fresh = _lot_record(conn, code)
        if int(fresh["quantity_on_hand"]) == 0 and int(fresh["quantity_quarantined"]) == 0:
            conn.execute(
                "UPDATE pyro_stock_lots SET status = 'disposed',"
                " quarantine_reason = '' WHERE id = ?",
                (lot["id"],),
            )
        elif int(fresh["quantity_quarantined"]) == 0 and fresh["status"] == "quarantined":
            conn.execute(
                "UPDATE pyro_stock_lots SET status = 'active',"
                " quarantine_reason = '' WHERE id = ?",
                (lot["id"],),
            )
        _event(
            conn, actor, int(lot["id"]), "disposal", amount, day.isoformat(), reason=clean_reason
        )
        audit.record(
            conn,
            actor,
            "pyro.lot_dispose",
            "pyro_stock_lot",
            int(lot["id"]),
            {"code": lot["code"], "quantity": amount, "reason": clean_reason},
        )
    return get_lot(conn, code)


# -------------------------------------------------------------------- plans


def _check_technician_for(
    technician_status: str, licence_expires_on: str, code: str, night: date
) -> None:
    if technician_status != "active":
        raise StateError(
            f"{code} is {technician_status} and cannot fire a plan",
            code="technician_not_active",
        )
    if parse_date(licence_expires_on, "licence_expires_on") < night:
        raise ConflictError(
            f"{code}'s licence expires {licence_expires_on}, before the"
            f" performance on {night.isoformat()}",
            code="licence_expired",
        )


def create_plan(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    performance_id: int,
    technician_code: str,
    notes: str = "",
) -> dict[str, Any]:
    """Draft a firing plan for one performance under one pyrotechnician."""
    actor = require_actor(actor)
    plan_code = clean_code(code, "firing plan code")
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] == "cancelled":
            raise StateError("performance is cancelled", code="performance_cancelled")
        technician = _technician_record(conn, technician_code)
        night = parse_datetime(str(performance["starts_at"]), "starts_at").date()
        _check_technician_for(
            str(technician["status"]),
            str(technician["licence_expires_on"]),
            str(technician["code"]),
            night,
        )
        if conn.execute("SELECT id FROM pyro_firing_plans WHERE code = ?", (plan_code,)).fetchone():
            raise ConflictError(f"firing plan {plan_code} already exists", code="plan_exists")
        live = conn.execute(
            "SELECT code FROM pyro_firing_plans WHERE performance_id = ?"
            " AND status IN ('draft', 'approved', 'fired')",
            (performance_id,),
        ).fetchone()
        if live is not None:
            raise ConflictError(
                f"performance #{performance_id} already has plan {live['code']}",
                code="plan_exists_for_performance",
            )
        cursor = conn.execute(
            "INSERT INTO pyro_firing_plans (code, performance_id,"
            " pyrotechnician_id, created_by, notes) VALUES (?, ?, ?, ?, ?)",
            (
                plan_code,
                performance_id,
                technician["id"],
                actor,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "pyro.plan_create",
            "pyro_firing_plan",
            int(cursor.lastrowid or 0),
            {"code": plan_code, "performance_id": performance_id, "technician": technician["code"]},
        )
    return get_plan(conn, plan_code)


def _plan_cues(conn: sqlite3.Connection, plan_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT c.*, e.code AS effect_code, e.hazard_class,"
        " e.min_distance_cm, l.code AS lot_code, l.expires_on AS lot_expires_on,"
        " l.status AS lot_status, l.quantity_on_hand AS lot_on_hand"
        " FROM pyro_firing_cues c"
        " JOIN pyro_effect_types e ON e.id = c.effect_type_id"
        " JOIN pyro_stock_lots l ON l.id = c.lot_id"
        " WHERE c.plan_id = ? ORDER BY c.cue_label",
        (plan_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def get_plan(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One firing plan with its cue list and totals."""
    plan = _plan_record(conn, code)
    cues = _plan_cues(conn, int(plan["id"]))
    plan["cues"] = cues
    plan["cue_count"] = len(cues)
    plan["planned_units"] = sum(int(cue["quantity"]) for cue in cues)
    plan["fired_units"] = sum(int(cue["fired_quantity"]) for cue in cues)
    plan["misfire_units"] = sum(int(cue["misfire_quantity"]) for cue in cues)
    plan["max_hazard_class"] = (
        max((str(cue["hazard_class"]) for cue in cues), key=lambda h: HAZARD_RANK[h])
        if cues
        else None
    )
    return plan


def list_plans(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    performance_id: int | None = None,
    technician_code: str | None = None,
) -> list[dict[str, Any]]:
    """Firing plans in performance order, optionally filtered."""
    if status is not None:
        choice(status, PLAN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("p.status = ?")
        params.append(status)
    if performance_id is not None:
        clauses.append("p.performance_id = ?")
        params.append(performance_id)
    if technician_code is not None:
        clauses.append("p.pyrotechnician_id = ?")
        params.append(_technician_record(conn, technician_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT p.code FROM pyro_firing_plans p"
        " JOIN performances pf ON pf.id = p.performance_id"
        f" {where} ORDER BY pf.starts_at, p.code",
        params,
    ).fetchall()
    return [get_plan(conn, str(row["code"])) for row in rows]


def _validate_cue(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    effect: dict[str, Any],
    lot: dict[str, Any],
    quantity: int,
    distance_cm: int,
    *,
    own_plan_reserved: int = 0,
) -> None:
    """Every gate one cue must pass, at drafting and again at approval."""
    night = parse_datetime(str(plan["performance_starts_at"]), "starts_at").date()
    if distance_cm < int(effect["min_distance_cm"]):
        raise ConflictError(
            f"{effect['code']} needs {effect['min_distance_cm']}cm from the"
            f" audience; {distance_cm}cm is too close",
            code="distance_too_close",
        )
    if not licence_covers(str(plan["licence_kind"]), str(effect["hazard_class"])):
        raise ConflictError(
            f"a {plan['licence_kind']} licence may not fire {effect['hazard_class']}"
            f" effects ({effect['code']})",
            code="licence_hazard_mismatch",
        )
    if int(lot["effect_type_id"]) != int(effect["id"]):
        raise ValidationError(
            f"lot {lot['code']} holds {lot['effect_code']}, not {effect['code']}",
            code="lot_effect_mismatch",
        )
    if lot["status"] != "active":
        raise StateError(f"lot {lot['code']} is {lot['status']}", code="lot_not_active")
    if parse_date(str(lot["expires_on"]), "expires_on") < night:
        raise ConflictError(
            f"lot {lot['code']} expires {lot['expires_on']}, before the"
            f" performance on {night.isoformat()}",
            code="lot_expired",
        )
    promised = _reserved(conn, int(lot["id"]), exclude_plan_id=int(plan["id"]))
    available = int(lot["quantity_on_hand"]) - promised - own_plan_reserved
    if quantity > available:
        raise ConflictError(
            f"lot {lot['code']} has {max(available, 0)} unpromised unit(s)," f" not {quantity}",
            code="insufficient_stock",
        )


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    plan_code: str,
    *,
    cue_label: str,
    effect_code: str,
    lot_code: str,
    quantity: int,
    distance_cm: int,
    position: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Add one cue to a draft plan, checking distance, licence and stock."""
    actor = require_actor(actor)
    label = clean_text(cue_label, "cue_label", max_length=32)
    bounded_int(quantity, "quantity", minimum=1, maximum=100_000)
    bounded_int(distance_cm, "distance_cm", minimum=1, maximum=100_000)
    with mutate(conn):
        plan = _plan_record(conn, plan_code)
        if plan["status"] != "draft":
            raise StateError(
                f"plan {plan['code']} is {plan['status']} and takes no new cues",
                code="bad_plan_transition",
            )
        effect = _effect_record(conn, effect_code)
        if effect["status"] != "active":
            raise StateError(f"effect {effect['code']} is retired", code="effect_retired")
        lot = _lot_record(conn, lot_code)
        own = sum(
            int(cue["quantity"])
            for cue in _plan_cues(conn, int(plan["id"]))
            if int(cue["lot_id"]) == int(lot["id"])
        )
        _validate_cue(conn, plan, effect, lot, quantity, distance_cm, own_plan_reserved=own)
        clash = conn.execute(
            "SELECT id FROM pyro_firing_cues WHERE plan_id = ? AND cue_label = ?",
            (plan["id"], label),
        ).fetchone()
        if clash is not None:
            raise ConflictError(f"plan {plan['code']} already has cue {label}", code="cue_exists")
        conn.execute(
            "INSERT INTO pyro_firing_cues (plan_id, cue_label, effect_type_id,"
            " lot_id, quantity, distance_cm, position, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan["id"],
                label,
                effect["id"],
                lot["id"],
                quantity,
                distance_cm,
                clean_text(position, "position", allow_empty=True),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "pyro.cue_add",
            "pyro_firing_plan",
            int(plan["id"]),
            {
                "code": plan["code"],
                "cue": label,
                "effect": effect["code"],
                "lot": lot["code"],
                "quantity": quantity,
            },
        )
    return get_plan(conn, plan_code)


def remove_cue(
    conn: sqlite3.Connection, actor: str, plan_code: str, cue_label: str
) -> dict[str, Any]:
    """Remove one cue from a draft plan, freeing its reservation."""
    actor = require_actor(actor)
    with mutate(conn):
        plan = _plan_record(conn, plan_code)
        if plan["status"] != "draft":
            raise StateError(
                f"plan {plan['code']} is {plan['status']}; cues are locked",
                code="bad_plan_transition",
            )
        cursor = conn.execute(
            "DELETE FROM pyro_firing_cues WHERE plan_id = ? AND cue_label = ?",
            (plan["id"], clean_text(cue_label, "cue_label", max_length=32)),
        )
        if cursor.rowcount == 0:
            raise NotFoundError(f"plan {plan['code']} has no cue {cue_label}", code="cue_not_found")
        audit.record(
            conn,
            actor,
            "pyro.cue_remove",
            "pyro_firing_plan",
            int(plan["id"]),
            {"code": plan["code"], "cue": cue_label},
        )
    return get_plan(conn, plan_code)


def approve_plan(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Approve a draft plan; the approver is never its creator.

    Every cue is re-checked against tonight's stock, expiry, licence
    and distances, because any of them may have moved since drafting.
    """
    actor = require_actor(actor)
    approved = parse_date(on, "on")
    with mutate(conn):
        plan = _plan_record(conn, code)
        if plan["status"] != "draft":
            raise StateError(f"plan {plan['code']} is {plan['status']}", code="bad_plan_transition")
        if actor.casefold() == str(plan["created_by"]).casefold():
            raise ConflictError(
                f"{plan['created_by']} drafted plan {plan['code']} and cannot approve it",
                code="approver_is_creator",
            )
        night = parse_datetime(str(plan["performance_starts_at"]), "starts_at").date()
        if approved > night:
            raise ValidationError(
                "a plan is approved by the performance date", code="bad_approval_date"
            )
        _check_technician_for(
            str(plan["technician_status"]),
            str(plan["licence_expires_on"]),
            str(plan["technician_code"]),
            night,
        )
        cues = _plan_cues(conn, int(plan["id"]))
        if not cues:
            raise StateError(f"plan {plan['code']} has no cues to approve", code="plan_empty")
        per_lot: dict[int, int] = {}
        for cue in cues:
            effect = _effect_record(conn, str(cue["effect_code"]))
            lot = _lot_record(conn, str(cue["lot_code"]))
            own = per_lot.get(int(lot["id"]), 0)
            _validate_cue(
                conn,
                plan,
                effect,
                lot,
                int(cue["quantity"]),
                int(cue["distance_cm"]),
                own_plan_reserved=own,
            )
            per_lot[int(lot["id"])] = own + int(cue["quantity"])
        conn.execute(
            "UPDATE pyro_firing_plans SET status = 'approved', approved_by = ?,"
            " approved_on = ? WHERE id = ?",
            (actor, approved.isoformat(), plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "pyro.plan_approve",
            "pyro_firing_plan",
            int(plan["id"]),
            {"code": plan["code"], "cues": len(cues)},
        )
    return get_plan(conn, code)


def cancel_plan(conn: sqlite3.Connection, actor: str, code: str, *, reason: str) -> dict[str, Any]:
    """Cancel a draft or approved plan, freeing its reservations."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500)
    with mutate(conn):
        plan = _plan_record(conn, code)
        if plan["status"] not in ("draft", "approved"):
            raise StateError(f"plan {plan['code']} is {plan['status']}", code="bad_plan_transition")
        conn.execute(
            "UPDATE pyro_firing_plans SET status = 'cancelled'," " cancel_reason = ? WHERE id = ?",
            (clean_reason, plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "pyro.plan_cancel",
            "pyro_firing_plan",
            int(plan["id"]),
            {"code": plan["code"], "reason": clean_reason},
        )
    return get_plan(conn, code)


def fire_plan(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    at: str,
    actuals: dict[str, tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Fire an approved plan, recording actuals per cue.

    ``actuals`` maps a cue label to ``(fired, misfired)``; cues not
    named fired in full. Fired and misfired units leave the shelf,
    the unspent remainder stays, and any misfire quarantines the
    lot's whole remaining stock pending inspection.
    """
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        plan = _plan_record(conn, code)
        if plan["status"] != "approved":
            raise StateError(
                f"plan {plan['code']} is {plan['status']}; only an approved plan fires",
                code="bad_plan_transition",
            )
        night = parse_datetime(str(plan["performance_starts_at"]), "starts_at")
        if moment.date() != night.date():
            raise ValidationError(
                f"plan {plan['code']} fires on the performance date" f" {night.date().isoformat()}",
                code="bad_firing_date",
            )
        _check_technician_for(
            str(plan["technician_status"]),
            str(plan["licence_expires_on"]),
            str(plan["technician_code"]),
            night.date(),
        )
        cues = _plan_cues(conn, int(plan["id"]))
        given = actuals or {}
        unknown = sorted(set(given) - {str(cue["cue_label"]) for cue in cues})
        if unknown:
            raise ValidationError(
                f"plan {plan['code']} has no cue(s): {', '.join(unknown)}",
                code="cue_not_found",
            )
        outcomes: list[tuple[dict[str, Any], int, int, str]] = []
        per_lot_spent: dict[int, int] = {}
        per_lot_misfire: dict[int, int] = {}
        for cue in cues:
            planned = int(cue["quantity"])
            fired, misfired = given.get(str(cue["cue_label"]), (planned, 0))
            bounded_int(fired, "fired_quantity", minimum=0, maximum=100_000)
            bounded_int(misfired, "misfire_quantity", minimum=0, maximum=100_000)
            if fired + misfired > planned:
                raise ValidationError(
                    f"cue {cue['cue_label']} planned {planned} unit(s);"
                    f" {fired} fired + {misfired} misfired exceeds it",
                    code="actuals_exceed_plan",
                )
            if misfired and fired:
                status = "partial"
            elif misfired:
                status = "misfired"
            elif fired:
                status = "fired"
            else:
                status = "skipped"
            outcomes.append((cue, fired, misfired, status))
            lot_id = int(cue["lot_id"])
            per_lot_spent[lot_id] = per_lot_spent.get(lot_id, 0) + fired + misfired
            per_lot_misfire[lot_id] = per_lot_misfire.get(lot_id, 0) + misfired
        for lot_id, spent in per_lot_spent.items():
            row = conn.execute(
                "SELECT code, quantity_on_hand FROM pyro_stock_lots WHERE id = ?",
                (lot_id,),
            ).fetchone()
            if spent > int(row["quantity_on_hand"]):
                raise ConflictError(
                    f"lot {row['code']} holds {row['quantity_on_hand']} unit(s);"
                    f" the plan spends {spent}",
                    code="insufficient_stock",
                )
        for cue, fired, misfired, status in outcomes:
            conn.execute(
                "UPDATE pyro_firing_cues SET status = ?, fired_quantity = ?,"
                " misfire_quantity = ? WHERE id = ?",
                (status, fired, misfired, cue["id"]),
            )
            _event(
                conn,
                actor,
                int(cue["lot_id"]),
                "fired",
                fired,
                moment.date().isoformat(),
                plan_id=int(plan["id"]),
                reason=f"cue {cue['cue_label']}",
            )
            _event(
                conn,
                actor,
                int(cue["lot_id"]),
                "misfire",
                misfired,
                moment.date().isoformat(),
                plan_id=int(plan["id"]),
                reason=f"cue {cue['cue_label']}",
            )
        for lot_id, spent in per_lot_spent.items():
            conn.execute(
                "UPDATE pyro_stock_lots SET quantity_on_hand ="
                " quantity_on_hand - ? WHERE id = ?",
                (spent, lot_id),
            )
            fresh = conn.execute(
                "SELECT code, quantity_on_hand, quantity_quarantined"
                " FROM pyro_stock_lots WHERE id = ?",
                (lot_id,),
            ).fetchone()
            remaining = int(fresh["quantity_on_hand"])
            if per_lot_misfire.get(lot_id, 0) > 0 and remaining > 0:
                conn.execute(
                    "UPDATE pyro_stock_lots SET quantity_on_hand = 0,"
                    " quantity_quarantined = quantity_quarantined + ?,"
                    " status = 'quarantined', quarantine_reason = ? WHERE id = ?",
                    (
                        remaining,
                        f"misfire on plan {plan['code']}; lot held for inspection",
                        lot_id,
                    ),
                )
                _event(
                    conn,
                    actor,
                    lot_id,
                    "quarantine",
                    remaining,
                    moment.date().isoformat(),
                    plan_id=int(plan["id"]),
                    reason=f"misfire on plan {plan['code']}",
                )
            elif remaining == 0 and int(fresh["quantity_quarantined"]) == 0:
                conn.execute(
                    "UPDATE pyro_stock_lots SET status = 'depleted' WHERE id = ?",
                    (lot_id,),
                )
        conn.execute(
            "UPDATE pyro_firing_plans SET status = 'fired', fired_at = ?" " WHERE id = ?",
            (format_datetime(moment), plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "pyro.plan_fire",
            "pyro_firing_plan",
            int(plan["id"]),
            {
                "code": plan["code"],
                "fired": sum(item[1] for item in outcomes),
                "misfired": sum(item[2] for item in outcomes),
            },
        )
    return get_plan(conn, code)


# ------------------------------------------------------------------ reports


def reconciliation_report(
    conn: sqlite3.Connection, *, magazine_code: str | None = None
) -> dict[str, Any]:
    """Balance the stock ledger against the shelves, lot by lot.

    For each lot: received must equal fired + misfired + disposed +
    on hand + quarantined. A non-zero variance means the ledger and
    the shelves disagree and needs investigating.
    """
    lots = list_lots(conn, magazine_code=magazine_code)
    rows: list[dict[str, Any]] = []
    for lot in lots:
        totals = {
            str(row["kind"]): int(row["n"])
            for row in conn.execute(
                "SELECT kind, SUM(quantity) AS n FROM pyro_stock_events"
                " WHERE lot_id = ? GROUP BY kind",
                (lot["id"],),
            ).fetchall()
        }
        fired = totals.get("fired", 0)
        misfired = totals.get("misfire", 0)
        disposed = totals.get("disposal", 0)
        accounted = (
            fired
            + misfired
            + disposed
            + int(lot["quantity_on_hand"])
            + int(lot["quantity_quarantined"])
        )
        rows.append(
            {
                "lot_code": lot["code"],
                "magazine_code": lot["magazine_code"],
                "effect_code": lot["effect_code"],
                "hazard_class": lot["hazard_class"],
                "status": lot["status"],
                "received": int(lot["quantity_received"]),
                "fired": fired,
                "misfired": misfired,
                "disposed": disposed,
                "on_hand": int(lot["quantity_on_hand"]),
                "quarantined": int(lot["quantity_quarantined"]),
                "reserved": int(lot["reserved"]),
                "variance": int(lot["quantity_received"]) - accounted,
                "value_cents": int(lot["value_cents"]),
                "quarantined_value_cents": int(lot["quarantined_value_cents"]),
            }
        )
    return {
        "magazine_code": magazine_code.upper() if magazine_code else None,
        "lots": rows,
        "lot_count": len(rows),
        "units_on_hand": sum(row["on_hand"] for row in rows),
        "units_quarantined": sum(row["quarantined"] for row in rows),
        "units_fired": sum(row["fired"] for row in rows),
        "units_misfired": sum(row["misfired"] for row in rows),
        "value_cents": sum(row["value_cents"] for row in rows),
        "quarantined_value_cents": sum(row["quarantined_value_cents"] for row in rows),
        "variance_lots": [row for row in rows if row["variance"] != 0],
        "variance_count": sum(1 for row in rows if row["variance"] != 0),
    }


def expiring_report(
    conn: sqlite3.Connection, *, as_of: str, within_days: int = 30
) -> dict[str, Any]:
    """Licences and stock lots expired or expiring inside a window."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    horizon = on + timedelta(days=within_days)
    licences: list[dict[str, Any]] = []
    for technician in list_technicians(conn, status="active", as_of=as_of):
        expires = parse_date(str(technician["licence_expires_on"]), "licence_expires_on")
        if expires <= horizon:
            licences.append(
                {**technician, "expired": expires < on, "days_left": (expires - on).days}
            )
    lots: list[dict[str, Any]] = []
    for lot in list_lots(conn, as_of=as_of):
        if lot["status"] in ("depleted", "disposed"):
            continue
        if int(lot["quantity_on_hand"]) + int(lot["quantity_quarantined"]) == 0:
            continue
        expires = parse_date(str(lot["expires_on"]), "expires_on")
        if expires <= horizon:
            lots.append({**lot, "expired": expires < on, "days_left": (expires - on).days})
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "licences": licences,
        "licence_count": len(licences),
        "expired_licences": sum(1 for item in licences if item["expired"]),
        "lots": lots,
        "lot_count": len(lots),
        "expired_lots": sum(1 for item in lots if item["expired"]),
        "units_at_risk": sum(
            int(item["quantity_on_hand"]) + int(item["quantity_quarantined"]) for item in lots
        ),
    }


def misfire_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> dict[str, Any]:
    """Misfires over a period by effect type and pyrotechnician."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    rows = conn.execute(
        "SELECT c.cue_label, c.quantity, c.fired_quantity, c.misfire_quantity,"
        " e.code AS effect_code, e.hazard_class, l.code AS lot_code,"
        " p.code AS plan_code, p.fired_at, t.code AS technician_code"
        " FROM pyro_firing_cues c"
        " JOIN pyro_firing_plans p ON p.id = c.plan_id"
        " JOIN pyro_effect_types e ON e.id = c.effect_type_id"
        " JOIN pyro_stock_lots l ON l.id = c.lot_id"
        " JOIN pyrotechnicians t ON t.id = p.pyrotechnician_id"
        " WHERE p.status = 'fired' AND substr(p.fired_at, 1, 10) BETWEEN ? AND ?"
        " ORDER BY p.fired_at, c.cue_label",
        (start.isoformat(), end.isoformat()),
    ).fetchall()
    cues = [dict(row) for row in rows]
    planned = sum(int(cue["quantity"]) for cue in cues)
    fired = sum(int(cue["fired_quantity"]) for cue in cues)
    misfired = sum(int(cue["misfire_quantity"]) for cue in cues)
    by_effect: dict[str, int] = {}
    by_technician: dict[str, int] = {}
    for cue in cues:
        if int(cue["misfire_quantity"]):
            by_effect[str(cue["effect_code"])] = by_effect.get(str(cue["effect_code"]), 0) + int(
                cue["misfire_quantity"]
            )
            by_technician[str(cue["technician_code"])] = by_technician.get(
                str(cue["technician_code"]), 0
            ) + int(cue["misfire_quantity"])
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "cues": cues,
        "cue_count": len(cues),
        "planned_units": planned,
        "fired_units": fired,
        "misfire_units": misfired,
        "misfire_rate_bp": (misfired * 10_000 // planned) if planned else 0,
        "by_effect": by_effect,
        "by_technician": by_technician,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen pyrotechnics position: licences, stock, plans, risk."""
    on = parse_date(as_of, "as_of")
    expiring = expiring_report(conn, as_of=as_of)
    reconciliation = reconciliation_report(conn)
    draft_plans = list_plans(conn, status="draft")
    approved_plans = list_plans(conn, status="approved")
    upcoming_approved = [
        plan for plan in approved_plans if str(plan["performance_starts_at"])[:10] >= on.isoformat()
    ]
    quarantined = list_lots(conn, status="quarantined")
    attention = (
        int(expiring["expired_licences"])
        + int(expiring["expired_lots"])
        + len(quarantined)
        + int(reconciliation["variance_count"])
        + sum(
            1
            for plan in draft_plans
            if str(plan["performance_starts_at"])[:10] <= (on + timedelta(days=7)).isoformat()
        )
    )
    return {
        "as_of": on.isoformat(),
        "active_technicians": len(list_technicians(conn, status="active")),
        "licences_expiring_soon": expiring["licence_count"],
        "expired_licences": expiring["expired_licences"],
        "units_on_hand": reconciliation["units_on_hand"],
        "units_quarantined": reconciliation["units_quarantined"],
        "stock_value_cents": reconciliation["value_cents"],
        "lots_expiring_soon": expiring["lot_count"],
        "expired_lots": expiring["expired_lots"],
        "quarantined_lots": len(quarantined),
        "draft_plans": len(draft_plans),
        "approved_upcoming_plans": len(upcoming_approved),
        "variance_lots": reconciliation["variance_count"],
        "attention_count": attention,
    }
