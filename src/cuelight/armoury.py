"""Stage armoury and weapons custody: licensed weapons, blanks, chain of custody.

The armourer's side of the house, distinct from ``fx`` (pyrotechnics
and licensed stores for effects) and ``choreo`` (fight sequences and
consent): here the objects are licensed stage weapons and blank
ammunition, and every movement is a custody record with a named
holder.

A **store** is a secure location at a venue with a capacity and an
inspection regime; a failed **inspection** quarantines the store --
nothing issues from it until a pass is recorded. An **armourer**
holds a certificate with an expiry; only an armourer whose
certificate is current on the day may issue, receive, transfer or
decommission a weapon. A **weapon** (blank-firing pistol, revolver,
rifle, shotgun, edged, other) carries its serial and licence
numbers, calibre, store, and a proof/inspection due date; it is in
store, issued, quarantined, in maintenance, decommissioned or lost,
and it cannot issue while quarantined, overdue proof, or from a
quarantined store.

**Blank ammunition** arrives in lots by calibre with an expiry.
**Custody** issues one weapon to a named holder for a performance
or rehearsal window, drawing blanks from a lot of matching calibre
that is in date; stock is reserved by the issue. Return reconciles
the blanks exactly -- fired plus returned plus misfired must equal
issued -- and any discrepancy, reported damage or misfire opens an
**incident** and quarantines the weapon until an armourer other
than the reporter closes it. Unreturned custody past its due-back
time is overdue and reported. **Maintenance** and proof records
push the next due date out; **decommissioning** is irreversible and
needs a method and certificate. Reports: blank stock reconciliation
per lot and calibre, overdue custody, the expiry horizon across
certificates, proof dates, inspections and blank lots, and a
weapon's full custody history. Money (purchase, maintenance, blank
unit cost) is integer USD cents.
"""

from __future__ import annotations

import sqlite3
from datetime import date, datetime, timedelta
from typing import Any

from cuelight import audit, people, productions, records, venues
from cuelight.db import mutate, row_dict
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_cents,
    bounded_int,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
)
from cuelight.validation import choice as _choice

STORE_STATUSES = ("active", "quarantined", "closed")
INSPECTION_OUTCOMES = ("pass", "fail")
ARMOURER_STATUSES = ("active", "suspended", "revoked")
CERTIFICATE_KINDS = ("stage_armourer", "firearms", "pyrotechnics", "other")
WEAPON_KINDS = (
    "blank_pistol",
    "blank_revolver",
    "blank_rifle",
    "blank_shotgun",
    "edged",
    "deactivated",
    "other",
)
BLANK_KINDS = WEAPON_KINDS[:4]
WEAPON_STATUSES = (
    "in_store",
    "issued",
    "quarantined",
    "maintenance",
    "decommissioned",
    "lost",
)
LOT_STATUSES = ("in_stock", "depleted", "expired", "quarantined")
CUSTODY_STATUSES = ("issued", "returned", "lost")
CUSTODY_PURPOSES = ("performance", "rehearsal", "fitting", "filming", "other")
INCIDENT_KINDS = (
    "misfire",
    "accidental_discharge",
    "damage",
    "discrepancy",
    "loss",
    "near_miss",
    "other",
)
INCIDENT_STATUSES = ("open", "under_investigation", "closed")
MAINTENANCE_KINDS = ("service", "repair", "proof", "inspection")
MAINTENANCE_OUTCOMES = ("returned_to_service", "quarantined")
PROOF_KINDS = ("proof", "inspection")
DECOMMISSION_METHODS = ("destroyed", "deactivated", "surrendered", "sold_licensed")
MAX_MONEY_CENTS = 10_000_000_000
PROOF_INTERVAL_DAYS = 365
INSPECTION_INTERVAL_DAYS = 182


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset({"armourers", "armoury_stores", "blank_lots", "stage_weapons"})
_LIST_FROM = frozenset(
    {
        "armourers",
        "armoury_stores",
        "blank_lots",
        "stage_weapons",
        "store_inspections",
        "weapon_custody",
        "weapon_incidents",
        "weapon_maintenance",
    }
)
_LIST_ORDERS = frozenset(
    {
        "code",
        "expires_on, code",
        "inspected_on DESC, id DESC",
        "issued_at, id",
        "occurred_at, id",
        "performed_on DESC, id DESC",
    }
)
_LIST_ID_COLUMNS = frozenset({"id"})


_records = records.RecordSet(
    code_tables=_CODE_TABLES,
    list_from=_LIST_FROM,
    list_orders=_LIST_ORDERS,
    list_id_columns=_LIST_ID_COLUMNS,
)
_list = _records.list_views
_by_code = _records.by_code
_check_unique = _records.check_unique


# ---------------------------------------------------------------------- stores


def _store_view(conn: sqlite3.Connection, store_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code FROM armoury_stores s"
        " LEFT JOIN venues v ON v.id = s.venue_id WHERE s.id = ?",
        (store_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"store #{store_id} does not exist", code="store_not_found")
    counts = conn.execute(
        "SELECT COUNT(*) AS weapons,"
        " COALESCE(SUM(status = 'in_store'), 0) AS in_store,"
        " COALESCE(SUM(status = 'issued'), 0) AS issued,"
        " COALESCE(SUM(status = 'quarantined'), 0) AS quarantined"
        " FROM stage_weapons WHERE store_id = ?"
        " AND status NOT IN ('decommissioned', 'lost')",
        (store_id,),
    ).fetchone()
    view["weapons"] = int(counts["weapons"])
    view["weapons_in_store"] = int(counts["in_store"])
    view["weapons_issued"] = int(counts["issued"])
    view["weapons_quarantined"] = int(counts["quarantined"])
    view["places_left"] = int(view["capacity"]) - view["weapons"]
    return view


def get_store(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one armoury store by code."""
    row = _by_code(conn, "armoury_stores", code, "store", "store code")
    return _store_view(conn, int(row["id"]))


def create_store(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    venue_code: str | None = None,
    capacity: int = 20,
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a secure weapons store."""
    store_code = clean_code(code, "store code")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code) if venue_code else None
        capacity = bounded_int(capacity, "capacity", minimum=1, maximum=10000)
        _check_unique(conn, "armoury_stores", store_code, "store")
        cursor = conn.execute(
            "INSERT INTO armoury_stores (code, name, venue_id, capacity, location, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                store_code,
                clean_text(name, "name", max_length=160),
                int(venue["id"]) if venue else None,
                capacity,
                clean_text(location, "location", max_length=200, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        store_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "armoury.store_create", "armoury_store", store_id, {"code": store_code}
        )
    return _store_view(conn, store_id)


def list_stores(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List armoury stores."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, STORE_STATUSES, "status"))
    return _list(conn, "armoury_stores", clauses, params, "code", lambda i: _store_view(conn, i))


def _inspection_view(conn: sqlite3.Connection, inspection_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, s.code AS store_code FROM store_inspections i"
        " JOIN armoury_stores s ON s.id = i.store_id WHERE i.id = ?",
        (inspection_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"inspection #{inspection_id} does not exist", code="inspection_not_found"
        )
    return view


def inspect_store(
    conn: sqlite3.Connection,
    actor: str,
    store_code: str,
    *,
    inspected_on: str,
    inspector: str,
    outcome: str,
    findings: str = "",
) -> dict[str, Any]:
    """Inspect a store: a fail quarantines it, a pass reopens it."""
    with mutate(conn):
        store = get_store(conn, store_code)
        if store["status"] == "closed":
            raise StateError(f"{store['code']} is closed", code="bad_transition")
        outcome = _choice(outcome, INSPECTION_OUTCOMES, "outcome")
        inspected = parse_date(inspected_on, "inspected_on")
        if store["last_inspected_on"] and inspected.isoformat() < store["last_inspected_on"]:
            raise ValidationError(
                "an inspection cannot predate the latest recorded inspection",
                code="bad_range",
            )
        if outcome == "fail" and not findings.strip():
            raise ValidationError("a failed inspection needs findings", code="findings_required")
        next_due = inspected + timedelta(days=INSPECTION_INTERVAL_DAYS)
        cursor = conn.execute(
            "INSERT INTO store_inspections (store_id, inspected_on, inspector, outcome,"
            " findings, next_due_on) VALUES (?, ?, ?, ?, ?, ?)",
            (
                store["id"],
                inspected.isoformat(),
                clean_text(inspector, "inspector", max_length=120),
                outcome,
                clean_text(findings, "findings", max_length=2000, allow_empty=True),
                next_due.isoformat() if outcome == "pass" else None,
            ),
        )
        inspection_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE armoury_stores SET status = ?, last_inspected_on = ?,"
            " inspection_due_on = ? WHERE id = ?",
            (
                "active" if outcome == "pass" else "quarantined",
                inspected.isoformat(),
                next_due.isoformat() if outcome == "pass" else inspected.isoformat(),
                store["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "armoury.store_inspect",
            "armoury_store",
            int(store["id"]),
            {"code": store["code"], "outcome": outcome},
        )
    return _inspection_view(conn, inspection_id)


def list_inspections(conn: sqlite3.Connection, store_code: str) -> list[dict[str, Any]]:
    """List a store's inspections, newest first."""
    store = get_store(conn, store_code)
    return _list(
        conn,
        "store_inspections",
        ["store_id = ?"],
        [store["id"]],
        "inspected_on DESC, id DESC",
        lambda i: _inspection_view(conn, i),
    )


def close_store(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Close an empty store."""
    with mutate(conn):
        store = get_store(conn, code)
        if store["status"] == "closed":
            raise StateError(f"{store['code']} is already closed", code="bad_transition")
        if int(store["weapons"]):
            raise StateError(
                f"{store['code']} still holds {store['weapons']} weapon(s)",
                code="store_not_empty",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE armoury_stores SET status = 'closed', status_on = ?,"
            " status_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), store["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.store_close",
            "armoury_store",
            int(store["id"]),
            {"code": store["code"]},
        )
    return _store_view(conn, int(store["id"]))


# ------------------------------------------------------------------- armourers


def _armourer_view(conn: sqlite3.Connection, armourer_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS person_code FROM armourers a"
        " LEFT JOIN people p ON p.id = a.person_id WHERE a.id = ?",
        (armourer_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"armourer #{armourer_id} does not exist", code="armourer_not_found")
    return view


def get_armourer(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one armourer by code."""
    row = _by_code(conn, "armourers", code, "armourer", "armourer code")
    return _armourer_view(conn, int(row["id"]))


def register_armourer(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    full_name: str,
    certificate_number: str,
    certificate_kind: str = "stage_armourer",
    issued_on: str,
    expires_on: str,
    person_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Register a certified armourer."""
    armourer_code = clean_code(code, "armourer code")
    kind = _choice(certificate_kind, CERTIFICATE_KINDS, "certificate_kind")
    with mutate(conn):
        person = people.get_person(conn, person_code) if person_code else None
        issued = parse_date(issued_on, "issued_on")
        expires = parse_date(expires_on, "expires_on")
        if expires <= issued:
            raise ValidationError("expires_on must follow issued_on", code="bad_range")
        number = clean_text(certificate_number, "certificate_number", max_length=60)
        _check_unique(conn, "armourers", armourer_code, "armourer")
        if conn.execute(
            "SELECT id FROM armourers WHERE certificate_number = ?", (number,)
        ).fetchone():
            raise ConflictError(
                f"certificate {number} is already registered",
                code="certificate_taken",
            )
        cursor = conn.execute(
            "INSERT INTO armourers (code, full_name, person_id, certificate_number,"
            " certificate_kind, issued_on, expires_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                armourer_code,
                clean_text(full_name, "full_name", max_length=120),
                int(person["id"]) if person else None,
                number,
                kind,
                issued.isoformat(),
                expires.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        armourer_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "armoury.armourer_register",
            "armourer",
            armourer_id,
            {"code": armourer_code},
        )
    return _armourer_view(conn, armourer_id)


def list_armourers(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """List armourers."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ARMOURER_STATUSES, "status"))
    return _list(conn, "armourers", clauses, params, "code", lambda i: _armourer_view(conn, i))


def renew_armourer(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    issued_on: str,
    expires_on: str,
    certificate_number: str | None = None,
) -> dict[str, Any]:
    """Renew an armourer's certificate."""
    with mutate(conn):
        armourer = get_armourer(conn, code)
        if armourer["status"] == "revoked":
            raise StateError(f"{armourer['code']} is revoked", code="bad_transition")
        issued = parse_date(issued_on, "issued_on")
        expires = parse_date(expires_on, "expires_on")
        if expires <= issued:
            raise ValidationError("expires_on must follow issued_on", code="bad_range")
        if issued.isoformat() < armourer["issued_on"]:
            raise ValidationError(
                "a renewal cannot predate the current certificate", code="bad_range"
            )
        number = (
            clean_text(certificate_number, "certificate_number", max_length=60)
            if certificate_number
            else armourer["certificate_number"]
        )
        if (
            number != armourer["certificate_number"]
            and conn.execute(
                "SELECT id FROM armourers WHERE certificate_number = ? AND id <> ?",
                (number, armourer["id"]),
            ).fetchone()
        ):
            raise ConflictError(
                f"certificate {number} is already registered", code="certificate_taken"
            )
        conn.execute(
            "UPDATE armourers SET certificate_number = ?, issued_on = ?, expires_on = ?"
            " WHERE id = ?",
            (number, issued.isoformat(), expires.isoformat(), armourer["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.armourer_renew",
            "armourer",
            int(armourer["id"]),
            {"code": armourer["code"]},
        )
    return _armourer_view(conn, int(armourer["id"]))


def set_armourer_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Suspend, reinstate or revoke an armourer."""
    with mutate(conn):
        armourer = get_armourer(conn, code)
        status = _choice(status, ARMOURER_STATUSES, "status")
        day = parse_date(on, "on")
        allowed = {
            "active": ("suspended", "revoked"),
            "suspended": ("active", "revoked"),
            "revoked": (),
        }
        if status not in allowed[str(armourer["status"])]:
            raise StateError(
                f"{armourer['code']} is {armourer['status']} and cannot become {status}",
                code="bad_transition",
            )
        if status != "active" and not note.strip():
            raise ValidationError(f"{status} needs a note", code="note_required")
        conn.execute(
            "UPDATE armourers SET status = ?, status_on = ?, status_note = ? WHERE id = ?",
            (
                status,
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                armourer["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "armoury.armourer_status",
            "armourer",
            int(armourer["id"]),
            {"code": armourer["code"], "status": status},
        )
    return _armourer_view(conn, int(armourer["id"]))


def _require_current_armourer(armourer: dict[str, Any], on: date) -> None:
    if armourer["status"] != "active":
        raise StateError(
            f"armourer {armourer['code']} is {armourer['status']}",
            code="armourer_not_active",
        )
    if not armourer["issued_on"] <= on.isoformat() <= armourer["expires_on"]:
        raise StateError(
            f"armourer {armourer['code']}'s certificate is not current on"
            f" {on.isoformat()} (expires {armourer['expires_on']})",
            code="certificate_not_current",
        )


# --------------------------------------------------------------------- weapons


def _weapon_view(conn: sqlite3.Connection, weapon_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, s.code AS store_code, s.status AS store_status,"
        " holder.code AS holder_code"
        " FROM stage_weapons w JOIN armoury_stores s ON s.id = w.store_id"
        " LEFT JOIN weapon_custody c ON c.weapon_id = w.id AND c.status = 'issued'"
        " LEFT JOIN people holder ON holder.id = c.holder_id WHERE w.id = ?",
        (weapon_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"weapon #{weapon_id} does not exist", code="weapon_not_found")
    incidents = conn.execute(
        "SELECT COUNT(*) AS total,"
        " COALESCE(SUM(status IN ('open', 'under_investigation')), 0) AS open_count"
        " FROM weapon_incidents WHERE weapon_id = ?",
        (weapon_id,),
    ).fetchone()
    view["incidents"] = int(incidents["total"])
    view["open_incidents"] = int(incidents["open_count"])
    custody = conn.execute(
        "SELECT COUNT(*) AS issues,"
        " COALESCE(SUM(blanks_fired), 0) AS fired,"
        " COALESCE(SUM(blanks_misfired), 0) AS misfired"
        " FROM weapon_custody WHERE weapon_id = ?",
        (weapon_id,),
    ).fetchone()
    view["custody_issues"] = int(custody["issues"])
    view["blanks_fired_total"] = int(custody["fired"])
    view["blanks_misfired_total"] = int(custody["misfired"])
    return view


def get_weapon(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one weapon by code."""
    row = _by_code(conn, "stage_weapons", code, "weapon", "weapon code")
    return _weapon_view(conn, int(row["id"]))


def register_weapon(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    store_code: str,
    serial_number: str,
    licence_number: str = "",
    make_model: str = "",
    calibre: str = "",
    acquired_on: str | None = None,
    proof_due_on: str | None = None,
    purchase_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register a licensed stage weapon into a store with room for it."""
    weapon_code = clean_code(code, "weapon code")
    kind = _choice(kind, WEAPON_KINDS, "kind")
    with mutate(conn):
        store = get_store(conn, store_code)
        if store["status"] == "closed":
            raise StateError(f"store {store['code']} is closed", code="store_closed")
        if store["status"] == "quarantined":
            raise StateError(f"store {store['code']} is quarantined", code="store_quarantined")
        if int(store["places_left"]) < 1:
            raise StateError(f"store {store['code']} is full", code="store_full")
        serial = clean_text(serial_number, "serial_number", max_length=60)
        if kind in BLANK_KINDS and not calibre.strip():
            raise ValidationError("a blank-firing weapon needs a calibre", code="calibre_required")
        acquired = parse_date(acquired_on, "acquired_on") if acquired_on else None
        proof_due = parse_date(proof_due_on, "proof_due_on") if proof_due_on else None
        if acquired is not None and proof_due is None:
            proof_due = acquired + timedelta(days=PROOF_INTERVAL_DAYS)
        if acquired is not None and proof_due is not None and proof_due < acquired:
            raise ValidationError("proof_due_on precedes acquired_on", code="bad_range")
        purchase = bounded_cents(purchase_cents, "purchase_cents", maximum=MAX_MONEY_CENTS)
        _check_unique(conn, "stage_weapons", weapon_code, "weapon")
        if conn.execute(
            "SELECT id FROM stage_weapons WHERE serial_number = ?", (serial,)
        ).fetchone():
            raise ConflictError(f"serial {serial} is already registered", code="serial_taken")
        cursor = conn.execute(
            "INSERT INTO stage_weapons (code, kind, store_id, serial_number,"
            " licence_number, make_model, calibre, acquired_on, proof_due_on,"
            " purchase_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                weapon_code,
                kind,
                store["id"],
                serial,
                clean_text(licence_number, "licence_number", max_length=60, allow_empty=True),
                clean_text(make_model, "make_model", max_length=120, allow_empty=True),
                clean_text(calibre, "calibre", max_length=40, allow_empty=True),
                acquired.isoformat() if acquired else None,
                proof_due.isoformat() if proof_due else None,
                purchase,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        weapon_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "armoury.weapon_register",
            "stage_weapon",
            weapon_id,
            {"code": weapon_code, "kind": kind, "store": store["code"]},
        )
    return _weapon_view(conn, weapon_id)


def list_weapons(
    conn: sqlite3.Connection,
    *,
    store_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List weapons, optionally by store, kind or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if store_code is not None:
        clauses.append("store_id = ?")
        params.append(get_store(conn, store_code)["id"])
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, WEAPON_KINDS, "kind"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, WEAPON_STATUSES, "status"))
    return _list(conn, "stage_weapons", clauses, params, "code", lambda i: _weapon_view(conn, i))


def transfer_weapon(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    to_store_code: str,
    armourer_code: str,
    on: str,
) -> dict[str, Any]:
    """Transfer an in-store weapon between stores, armourer-supervised."""
    with mutate(conn):
        weapon = get_weapon(conn, code)
        if weapon["status"] != "in_store":
            raise StateError(
                f"{weapon['code']} is {weapon['status']}; only in-store weapons transfer",
                code="bad_transition",
            )
        destination = get_store(conn, to_store_code)
        if destination["id"] == weapon["store_id"]:
            raise ValidationError("the weapon is already in that store", code="bad_transfer")
        if destination["status"] == "closed":
            raise StateError(f"store {destination['code']} is closed", code="store_closed")
        if destination["status"] == "quarantined":
            raise StateError(
                f"store {destination['code']} is quarantined", code="store_quarantined"
            )
        if int(destination["places_left"]) < 1:
            raise StateError(f"store {destination['code']} is full", code="store_full")
        armourer = get_armourer(conn, armourer_code)
        day = parse_date(on, "on")
        _require_current_armourer(armourer, day)
        conn.execute(
            "UPDATE stage_weapons SET store_id = ? WHERE id = ?",
            (destination["id"], weapon["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.weapon_transfer",
            "stage_weapon",
            int(weapon["id"]),
            {
                "code": weapon["code"],
                "from": weapon["store_code"],
                "to": destination["code"],
                "armourer": armourer["code"],
            },
        )
    return _weapon_view(conn, int(weapon["id"]))


def decommission_weapon(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    armourer_code: str,
    on: str,
    method: str,
    certificate: str,
) -> dict[str, Any]:
    """Decommission a weapon irreversibly, with method and certificate."""
    with mutate(conn):
        weapon = get_weapon(conn, code)
        if weapon["status"] in ("issued", "decommissioned", "lost"):
            raise StateError(
                f"{weapon['code']} is {weapon['status']} and cannot be decommissioned",
                code="bad_transition",
            )
        if int(weapon["open_incidents"]):
            raise StateError(f"{weapon['code']} has open incidents", code="open_incidents")
        method = _choice(method, DECOMMISSION_METHODS, "method")
        armourer = get_armourer(conn, armourer_code)
        day = parse_date(on, "on")
        _require_current_armourer(armourer, day)
        conn.execute(
            "UPDATE stage_weapons SET status = 'decommissioned',"
            " decommissioned_on = ?, decommission_method = ?,"
            " decommission_certificate = ? WHERE id = ?",
            (
                day.isoformat(),
                method,
                clean_text(certificate, "certificate", max_length=80),
                weapon["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "armoury.weapon_decommission",
            "stage_weapon",
            int(weapon["id"]),
            {"code": weapon["code"], "method": method},
        )
    return _weapon_view(conn, int(weapon["id"]))


def report_weapon_lost(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Report a weapon lost (an open custody record is marked lost too)."""
    with mutate(conn):
        weapon = get_weapon(conn, code)
        if weapon["status"] in ("decommissioned", "lost"):
            raise StateError(
                f"{weapon['code']} is already {weapon['status']}", code="bad_transition"
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE stage_weapons SET status = 'lost', status_on = ?, status_note = ?"
            " WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), weapon["id"]),
        )
        conn.execute(
            "UPDATE weapon_custody SET status = 'lost' WHERE weapon_id = ?"
            " AND status = 'issued'",
            (weapon["id"],),
        )
        cursor = conn.execute(
            "INSERT INTO weapon_incidents (weapon_id, kind, occurred_at, description,"
            " reported_by) VALUES (?, 'loss', ?, ?, ?)",
            (
                weapon["id"],
                f"{day.isoformat()}T00:00",
                clean_text(note, "note", max_length=500),
                actor,
            ),
        )
        audit.record(
            conn,
            actor,
            "armoury.weapon_lost",
            "stage_weapon",
            int(weapon["id"]),
            {"code": weapon["code"], "incident_id": int(cursor.lastrowid or 0)},
        )
    return _weapon_view(conn, int(weapon["id"]))


# ------------------------------------------------------------------ blank lots


def _lot_sums(conn: sqlite3.Connection, lot_id: int) -> dict[str, int]:
    row = conn.execute(
        "SELECT COALESCE(SUM(blanks_issued), 0) AS issued,"
        " COALESCE(SUM(CASE WHEN status = 'returned' THEN blanks_returned END), 0)"
        "   AS returned,"
        " COALESCE(SUM(CASE WHEN status = 'returned' THEN blanks_fired END), 0) AS fired,"
        " COALESCE(SUM(CASE WHEN status = 'returned' THEN blanks_misfired END), 0)"
        "   AS misfired,"
        " COALESCE(SUM(CASE WHEN status = 'issued' THEN blanks_issued END), 0)"
        "   AS outstanding,"
        " COALESCE(SUM(CASE WHEN status = 'lost' THEN blanks_issued END), 0)"
        "   AS lost"
        " FROM weapon_custody WHERE lot_id = ?",
        (lot_id,),
    ).fetchone()
    return {
        key: int(row[key])
        for key in ("issued", "returned", "fired", "misfired", "outstanding", "lost")
    }


def _lot_view(conn: sqlite3.Connection, lot_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM blank_lots WHERE id = ?", (lot_id,)).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"blank lot #{lot_id} does not exist", code="lot_not_found")
    sums = _lot_sums(conn, lot_id)
    view["issued_total"] = sums["issued"]
    view["returned_total"] = sums["returned"]
    view["fired_total"] = sums["fired"]
    view["misfired_total"] = sums["misfired"]
    view["outstanding"] = sums["outstanding"]
    view["lost_total"] = sums["lost"]
    # Available = received - fired - misfired - outstanding - lost - written
    # off. Returned blanks go back into stock; blanks out on custody or lost
    # with a weapon do not.
    view["available"] = (
        int(view["quantity_received"])
        - sums["fired"]
        - sums["misfired"]
        - sums["outstanding"]
        - sums["lost"]
        - int(view["written_off"])
    )
    view["stock_value_cents"] = view["available"] * int(view["unit_cost_cents"])
    return view


def get_lot(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one blank lot by code, with reconciliation totals."""
    row = _by_code(conn, "blank_lots", code, "lot", "lot code")
    return _lot_view(conn, int(row["id"]))


def receive_lot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    calibre: str,
    quantity: int,
    received_on: str,
    expires_on: str,
    supplier: str = "",
    unit_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Receive a lot of blank ammunition."""
    lot_code = clean_code(code, "lot code")
    quantity = bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
    received = parse_date(received_on, "received_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= received:
        raise ValidationError("expires_on must follow received_on", code="bad_range")
    unit_cost = bounded_cents(unit_cost_cents, "unit_cost_cents", maximum=MAX_MONEY_CENTS)
    with mutate(conn):
        _check_unique(conn, "blank_lots", lot_code, "lot")
        cursor = conn.execute(
            "INSERT INTO blank_lots (code, calibre, quantity_received, supplier,"
            " received_on, expires_on, unit_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                lot_code,
                clean_text(calibre, "calibre", max_length=40),
                quantity,
                clean_text(supplier, "supplier", max_length=120, allow_empty=True),
                received.isoformat(),
                expires.isoformat(),
                unit_cost,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        lot_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "armoury.lot_receive",
            "blank_lot",
            lot_id,
            {"code": lot_code, "quantity": quantity},
        )
    return _lot_view(conn, lot_id)


def list_lots(
    conn: sqlite3.Connection,
    *,
    calibre: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List blank lots."""
    clauses: list[str] = []
    params: list[Any] = []
    if calibre is not None:
        clauses.append("calibre = ?")
        params.append(clean_text(calibre, "calibre", max_length=40))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, LOT_STATUSES, "status"))
    return _list(
        conn, "blank_lots", clauses, params, "expires_on, code", lambda i: _lot_view(conn, i)
    )


def write_off_lot(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    quantity: int,
    on: str,
    reason: str,
) -> dict[str, Any]:
    """Write off damaged or expired blanks from a lot's available stock."""
    with mutate(conn):
        lot = get_lot(conn, code)
        quantity = bounded_int(quantity, "quantity", minimum=1, maximum=1_000_000)
        if quantity > int(lot["available"]):
            raise ValidationError(
                f"only {lot['available']} blanks are available to write off",
                code="insufficient_stock",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE blank_lots SET written_off = written_off + ?,"
            " status = CASE WHEN ? >= ? THEN 'depleted' ELSE status END"
            " WHERE id = ?",
            (quantity, quantity, int(lot["available"]), lot["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.lot_write_off",
            "blank_lot",
            int(lot["id"]),
            {
                "code": lot["code"],
                "quantity": quantity,
                "reason": clean_text(reason, "reason", max_length=500),
                "on": day.isoformat(),
            },
        )
    return _lot_view(conn, int(lot["id"]))


def quarantine_lot(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str
) -> dict[str, Any]:
    """Quarantine a blank lot (suspect batch); nothing issues from it."""
    with mutate(conn):
        lot = get_lot(conn, code)
        if lot["status"] != "in_stock":
            raise StateError(f"lot {lot['code']} is {lot['status']}", code="bad_transition")
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE blank_lots SET status = 'quarantined', status_on = ?,"
            " status_note = ? WHERE id = ?",
            (day.isoformat(), clean_text(note, "note", max_length=500), lot["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.lot_quarantine",
            "blank_lot",
            int(lot["id"]),
            {"code": lot["code"]},
        )
    return _lot_view(conn, int(lot["id"]))


def release_lot(conn: sqlite3.Connection, actor: str, code: str, *, on: str) -> dict[str, Any]:
    """Release a quarantined lot back into stock."""
    with mutate(conn):
        lot = get_lot(conn, code)
        if lot["status"] != "quarantined":
            raise StateError(f"lot {lot['code']} is not quarantined", code="bad_transition")
        day = parse_date(on, "on")
        if day.isoformat() > lot["expires_on"]:
            raise StateError(
                f"lot {lot['code']} expired on {lot['expires_on']}", code="lot_expired"
            )
        conn.execute(
            "UPDATE blank_lots SET status = 'in_stock', status_on = ? WHERE id = ?",
            (day.isoformat(), lot["id"]),
        )
        audit.record(
            conn, actor, "armoury.lot_release", "blank_lot", int(lot["id"]), {"code": lot["code"]}
        )
    return _lot_view(conn, int(lot["id"]))


# --------------------------------------------------------------------- custody


def _custody_view(conn: sqlite3.Connection, custody_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS weapon_code, w.kind AS weapon_kind,"
        " holder.code AS holder_code, holder.name AS holder_name,"
        " arm.code AS armourer_code, lot.code AS lot_code,"
        " prod.code AS production_code"
        " FROM weapon_custody c"
        " JOIN stage_weapons w ON w.id = c.weapon_id"
        " JOIN people holder ON holder.id = c.holder_id"
        " JOIN armourers arm ON arm.id = c.armourer_id"
        " LEFT JOIN blank_lots lot ON lot.id = c.lot_id"
        " LEFT JOIN productions prod ON prod.id = c.production_id"
        " WHERE c.id = ?",
        (custody_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"custody #{custody_id} does not exist", code="custody_not_found")
    return view


def issue_reasons(
    conn: sqlite3.Connection,
    weapon: dict[str, Any],
    armourer: dict[str, Any],
    lot: dict[str, Any] | None,
    blanks: int,
    at: datetime,
) -> list[str]:
    """Every reason a weapon may not issue at ``at``."""
    reasons: list[str] = []
    if weapon["status"] != "in_store":
        reasons.append(f"weapon is {weapon['status']}, not in store")
    if weapon["store_status"] == "quarantined":
        reasons.append("the store is quarantined after a failed inspection")
    if weapon["store_status"] == "closed":
        reasons.append("the store is closed")
    if weapon["proof_due_on"] and at.date().isoformat() > weapon["proof_due_on"]:
        reasons.append(f"proof was due on {weapon['proof_due_on']}")
    if int(weapon["open_incidents"]):
        reasons.append("the weapon has open incidents")
    if armourer["status"] != "active":
        reasons.append(f"armourer is {armourer['status']}")
    elif not armourer["issued_on"] <= at.date().isoformat() <= armourer["expires_on"]:
        reasons.append("the armourer's certificate is not current")
    if blanks:
        if weapon["kind"] not in BLANK_KINDS:
            reasons.append("blanks only issue with a blank-firing weapon")
        if lot is None:
            reasons.append("blanks need a lot to draw from")
        else:
            if lot["status"] != "in_stock":
                reasons.append(f"blank lot is {lot['status']}")
            if lot["calibre"] != weapon["calibre"]:
                reasons.append("blank calibre does not match the weapon")
            if at.date().isoformat() > lot["expires_on"]:
                reasons.append("the blank lot has expired")
            if blanks > int(lot["available"]):
                reasons.append(f"only {lot['available']} blanks are available in the lot")
    return reasons


def issue_weapon(
    conn: sqlite3.Connection,
    actor: str,
    weapon_code: str,
    *,
    holder_code: str,
    armourer_code: str,
    issued_at: str,
    due_back_at: str,
    purpose: str = "performance",
    production_code: str | None = None,
    performance_id: int | None = None,
    lot_code: str | None = None,
    blanks: int = 0,
    condition_out: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Issue a weapon to a named holder, drawing blanks from a lot."""
    with mutate(conn):
        weapon = get_weapon(conn, weapon_code)
        holder = people.get_person(conn, holder_code)
        if holder["status"] != "active":
            raise StateError(f"holder {holder['code']} is not active", code="holder_inactive")
        armourer = get_armourer(conn, armourer_code)
        purpose = _choice(purpose, CUSTODY_PURPOSES, "purpose")
        production = productions.get_production(conn, production_code) if production_code else None
        if performance_id is not None:
            performance = conn.execute(
                "SELECT id, production_id FROM performances WHERE id = ?", (performance_id,)
            ).fetchone()
            if performance is None:
                raise NotFoundError(
                    f"performance #{performance_id} does not exist",
                    code="performance_not_found",
                )
            if production is not None and int(performance["production_id"]) != int(
                production["id"]
            ):
                raise ValidationError(
                    "the performance belongs to a different production",
                    code="production_mismatch",
                )
            if production is None:
                production = productions.get_production(
                    conn,
                    str(
                        conn.execute(
                            "SELECT code FROM productions WHERE id = ?",
                            (performance["production_id"],),
                        ).fetchone()["code"]
                    ),
                )
        lot = get_lot(conn, lot_code) if lot_code else None
        blanks = bounded_int(blanks, "blanks", minimum=0, maximum=100000)
        if lot is not None and not blanks:
            raise ValidationError(
                "a blank lot is only drawn on when blanks issue", code="lot_without_blanks"
            )
        issued = parse_datetime(issued_at, "issued_at")
        due_back = parse_datetime(due_back_at, "due_back_at")
        if due_back <= issued:
            raise ValidationError("due_back_at must follow issued_at", code="bad_range")
        reasons = issue_reasons(conn, weapon, armourer, lot, blanks, issued)
        if reasons:
            raise StateError(
                f"{weapon['code']} cannot issue: {'; '.join(reasons)}", code="issue_blocked"
            )
        cursor = conn.execute(
            "INSERT INTO weapon_custody (weapon_id, holder_id, armourer_id,"
            " production_id, performance_id, purpose, lot_id, blanks_issued,"
            " issued_at, due_back_at, condition_out, issued_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                weapon["id"],
                holder["id"],
                armourer["id"],
                int(production["id"]) if production else None,
                performance_id,
                purpose,
                int(lot["id"]) if lot else None,
                blanks,
                format_datetime(issued),
                format_datetime(due_back),
                clean_text(condition_out, "condition_out", max_length=500, allow_empty=True),
                actor,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        custody_id = int(cursor.lastrowid or 0)
        conn.execute("UPDATE stage_weapons SET status = 'issued' WHERE id = ?", (weapon["id"],))
        audit.record(
            conn,
            actor,
            "armoury.weapon_issue",
            "weapon_custody",
            custody_id,
            {
                "weapon": weapon["code"],
                "holder": holder["code"],
                "armourer": armourer["code"],
                "blanks": blanks,
            },
        )
    return _custody_view(conn, custody_id)


def return_weapon(
    conn: sqlite3.Connection,
    actor: str,
    custody_id: int,
    *,
    armourer_code: str,
    returned_at: str,
    blanks_fired: int = 0,
    blanks_returned: int = 0,
    blanks_misfired: int = 0,
    condition_in: str = "",
    discrepancy_note: str = "",
    damage_note: str = "",
) -> dict[str, Any]:
    """Return a weapon, reconciling its blanks exactly.

    Fired plus returned plus misfired must equal issued; a shortfall
    is accepted only with a discrepancy note, which opens an incident
    and quarantines the weapon. Misfires do the same. A clean return
    puts the weapon back in store.
    """
    with mutate(conn):
        custody = _custody_view(conn, custody_id)
        if custody["status"] != "issued":
            raise StateError(f"custody #{custody_id} is {custody['status']}", code="bad_transition")
        armourer = get_armourer(conn, armourer_code)
        returned = parse_datetime(returned_at, "returned_at")
        _require_current_armourer(armourer, returned.date())
        if format_datetime(returned) < custody["issued_at"]:
            raise ValidationError("returned_at precedes the issue", code="bad_range")
        fired = bounded_int(blanks_fired, "blanks_fired", minimum=0, maximum=100000)
        back = bounded_int(blanks_returned, "blanks_returned", minimum=0, maximum=100000)
        misfired = bounded_int(blanks_misfired, "blanks_misfired", minimum=0, maximum=100000)
        issued_blanks = int(custody["blanks_issued"])
        accounted = fired + back + misfired
        if accounted > issued_blanks:
            raise ValidationError(
                "more blanks accounted for than were issued", code="blank_overcount"
            )
        shortfall = issued_blanks - accounted
        if shortfall and not discrepancy_note.strip():
            raise ValidationError(
                f"{shortfall} blank(s) unaccounted for; a discrepancy note is required",
                code="blank_discrepancy",
            )
        damage = clean_text(damage_note, "damage_note", max_length=1000, allow_empty=True)
        late_minutes = max(
            int((returned - parse_datetime(custody["due_back_at"], "due_back_at")).total_seconds())
            // 60,
            0,
        )
        weapon = get_weapon(conn, str(custody["weapon_code"]))
        quarantined = bool(shortfall or misfired or damage or int(weapon["open_incidents"]))
        conn.execute(
            "UPDATE weapon_custody SET status = 'returned', returned_at = ?,"
            " returned_to_armourer_id = ?, blanks_fired = ?, blanks_returned = ?,"
            " blanks_misfired = ?, condition_in = ?, discrepancy_note = ?,"
            " late_minutes = ? WHERE id = ?",
            (
                format_datetime(returned),
                armourer["id"],
                fired,
                back,
                misfired,
                clean_text(condition_in, "condition_in", max_length=500, allow_empty=True),
                clean_text(discrepancy_note, "discrepancy_note", max_length=1000, allow_empty=True),
                late_minutes,
                custody_id,
            ),
        )
        conn.execute(
            "UPDATE stage_weapons SET status = ? WHERE id = ?",
            ("quarantined" if quarantined else "in_store", custody["weapon_id"]),
        )
        if shortfall:
            conn.execute(
                "INSERT INTO weapon_incidents (weapon_id, custody_id, kind,"
                " occurred_at, description, reported_by)"
                " VALUES (?, ?, 'discrepancy', ?, ?, ?)",
                (
                    custody["weapon_id"],
                    custody_id,
                    format_datetime(returned),
                    clean_text(discrepancy_note, "discrepancy_note", max_length=1000),
                    actor,
                ),
            )
        if misfired:
            conn.execute(
                "INSERT INTO weapon_incidents (weapon_id, custody_id, kind,"
                " occurred_at, description, reported_by)"
                " VALUES (?, ?, 'misfire', ?, ?, ?)",
                (
                    custody["weapon_id"],
                    custody_id,
                    format_datetime(returned),
                    f"{misfired} misfired blank(s) on return",
                    actor,
                ),
            )
        if damage:
            conn.execute(
                "INSERT INTO weapon_incidents (weapon_id, custody_id, kind,"
                " occurred_at, description, reported_by)"
                " VALUES (?, ?, 'damage', ?, ?, ?)",
                (custody["weapon_id"], custody_id, format_datetime(returned), damage, actor),
            )
        audit.record(
            conn,
            actor,
            "armoury.weapon_return",
            "weapon_custody",
            custody_id,
            {
                "weapon": custody["weapon_code"],
                "fired": fired,
                "returned": back,
                "misfired": misfired,
                "shortfall": shortfall,
                "damaged": bool(damage),
                "late_minutes": late_minutes,
            },
        )
    view = _custody_view(conn, custody_id)
    view["shortfall"] = shortfall
    view["late_minutes"] = late_minutes
    return view


def list_custody(
    conn: sqlite3.Connection,
    *,
    weapon_code: str | None = None,
    holder_code: str | None = None,
    status: str | None = None,
    overdue_at: str | None = None,
) -> list[dict[str, Any]]:
    """List custody records, optionally only those overdue at a moment."""
    clauses: list[str] = []
    params: list[Any] = []
    if weapon_code is not None:
        clauses.append("weapon_id = ?")
        params.append(get_weapon(conn, weapon_code)["id"])
    if holder_code is not None:
        clauses.append("holder_id = ?")
        params.append(people.get_person(conn, holder_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, CUSTODY_STATUSES, "status"))
    if overdue_at is not None:
        clauses.append("status = 'issued' AND due_back_at < ?")
        params.append(format_datetime(parse_datetime(overdue_at, "overdue_at")))
    return _list(
        conn, "weapon_custody", clauses, params, "issued_at, id", lambda i: _custody_view(conn, i)
    )


# ------------------------------------------------------------------- incidents


def _incident_view(conn: sqlite3.Connection, incident_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, w.code AS weapon_code FROM weapon_incidents i"
        " JOIN stage_weapons w ON w.id = i.weapon_id WHERE i.id = ?",
        (incident_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"incident #{incident_id} does not exist", code="incident_not_found")
    return view


def record_incident(
    conn: sqlite3.Connection,
    actor: str,
    weapon_code: str,
    *,
    kind: str,
    occurred_at: str,
    description: str,
    custody_id: int | None = None,
) -> dict[str, Any]:
    """Record an incident; the weapon is quarantined until it closes."""
    with mutate(conn):
        weapon = get_weapon(conn, weapon_code)
        if weapon["status"] == "decommissioned":
            raise StateError(f"{weapon['code']} is decommissioned", code="bad_transition")
        kind = _choice(kind, INCIDENT_KINDS, "kind")
        occurred = parse_datetime(occurred_at, "occurred_at")
        if custody_id is not None:
            custody = _custody_view(conn, custody_id)
            if int(custody["weapon_id"]) != int(weapon["id"]):
                raise ValidationError(
                    "the custody record is for a different weapon", code="weapon_mismatch"
                )
        cursor = conn.execute(
            "INSERT INTO weapon_incidents (weapon_id, custody_id, kind, occurred_at,"
            " description, reported_by) VALUES (?, ?, ?, ?, ?, ?)",
            (
                weapon["id"],
                custody_id,
                kind,
                format_datetime(occurred),
                clean_text(description, "description", max_length=2000),
                actor,
            ),
        )
        incident_id = int(cursor.lastrowid or 0)
        if weapon["status"] in ("in_store", "maintenance"):
            conn.execute(
                "UPDATE stage_weapons SET status = 'quarantined' WHERE id = ?",
                (weapon["id"],),
            )
        audit.record(
            conn,
            actor,
            "armoury.incident_record",
            "weapon_incident",
            incident_id,
            {"weapon": weapon["code"], "kind": kind},
        )
    return _incident_view(conn, incident_id)


def advance_incident(
    conn: sqlite3.Connection,
    actor: str,
    incident_id: int,
    *,
    outcome: str,
    on: str,
    armourer_code: str | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Investigate or close an incident.

    Closing needs a current armourer other than the reporter and,
    when it was the last open incident on a quarantined weapon,
    returns the weapon to store.
    """
    with mutate(conn):
        incident = _incident_view(conn, incident_id)
        outcome = _choice(outcome, ("under_investigation", "closed"), "outcome")
        allowed = {
            "open": ("under_investigation", "closed"),
            "under_investigation": ("closed",),
            "closed": (),
        }
        if outcome not in allowed[str(incident["status"])]:
            raise StateError(
                f"incident #{incident_id} is {incident['status']} and cannot become" f" {outcome}",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        if outcome == "closed":
            if actor == incident["reported_by"]:
                raise StateError("an incident cannot be closed by its reporter", code="same_actor")
            if armourer_code is None:
                raise ValidationError(
                    "closing an incident needs an armourer", code="armourer_required"
                )
            armourer = get_armourer(conn, armourer_code)
            reporter = str(incident["reported_by"]).casefold()
            if reporter in {
                str(armourer["code"]).casefold(),
                str(armourer["full_name"]).casefold(),
            }:
                raise StateError("an incident cannot be closed by its reporter", code="same_actor")
            _require_current_armourer(armourer, day)
            if not note.strip():
                raise ValidationError("closing an incident needs a note", code="note_required")
        conn.execute(
            "UPDATE weapon_incidents SET status = ?, decided_on = ?, decided_by = ?,"
            " decision_note = ? WHERE id = ?",
            (
                outcome,
                day.isoformat() if outcome == "closed" else None,
                actor,
                clean_text(note, "note", max_length=1000, allow_empty=True),
                incident_id,
            ),
        )
        if outcome == "closed":
            weapon = _weapon_view(conn, int(incident["weapon_id"]))
            if weapon["status"] == "quarantined" and int(weapon["open_incidents"]) <= 1:
                conn.execute(
                    "UPDATE stage_weapons SET status = 'in_store' WHERE id = ?",
                    (weapon["id"],),
                )
        audit.record(
            conn,
            actor,
            "armoury.incident_advance",
            "weapon_incident",
            incident_id,
            {"weapon": incident["weapon_code"], "outcome": outcome},
        )
    return _incident_view(conn, incident_id)


def list_incidents(
    conn: sqlite3.Connection,
    *,
    weapon_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List weapon incidents."""
    clauses: list[str] = []
    params: list[Any] = []
    if weapon_code is not None:
        clauses.append("weapon_id = ?")
        params.append(get_weapon(conn, weapon_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, INCIDENT_STATUSES, "status"))
    if kind is not None:
        clauses.append("kind = ?")
        params.append(_choice(kind, INCIDENT_KINDS, "kind"))
    return _list(
        conn,
        "weapon_incidents",
        clauses,
        params,
        "occurred_at, id",
        lambda i: _incident_view(conn, i),
    )


# ----------------------------------------------------------------- maintenance


def _maintenance_view(conn: sqlite3.Connection, maintenance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, w.code AS weapon_code FROM weapon_maintenance m"
        " JOIN stage_weapons w ON w.id = m.weapon_id WHERE m.id = ?",
        (maintenance_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"maintenance #{maintenance_id} does not exist", code="maintenance_not_found"
        )
    return view


def send_to_maintenance(
    conn: sqlite3.Connection, actor: str, code: str, *, on: str, note: str = ""
) -> dict[str, Any]:
    """Send an in-store or quarantined weapon to maintenance."""
    with mutate(conn):
        weapon = get_weapon(conn, code)
        if weapon["status"] not in ("in_store", "quarantined"):
            raise StateError(
                f"{weapon['code']} is {weapon['status']} and cannot go to maintenance",
                code="bad_transition",
            )
        day = parse_date(on, "on")
        conn.execute(
            "UPDATE stage_weapons SET status = 'maintenance', status_on = ?,"
            " status_note = ? WHERE id = ?",
            (
                day.isoformat(),
                clean_text(note, "note", max_length=500, allow_empty=True),
                weapon["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "armoury.weapon_maintenance_send",
            "stage_weapon",
            int(weapon["id"]),
            {"code": weapon["code"]},
        )
    return _weapon_view(conn, int(weapon["id"]))


def record_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    kind: str,
    on: str,
    performed_by: str,
    outcome: str = "returned_to_service",
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Record service/repair/proof; proof and inspection push the due date out."""
    with mutate(conn):
        weapon = get_weapon(conn, code)
        if weapon["status"] in ("issued", "decommissioned", "lost"):
            raise StateError(
                f"{weapon['code']} is {weapon['status']}; maintenance needs it in hand",
                code="bad_transition",
            )
        kind = _choice(kind, MAINTENANCE_KINDS, "kind")
        outcome = _choice(outcome, MAINTENANCE_OUTCOMES, "outcome")
        if outcome == "returned_to_service" and int(weapon["open_incidents"]):
            raise StateError(
                f"{weapon['code']} has open incidents; close them before it" " returns to service",
                code="open_incidents",
            )
        day = parse_date(on, "on")
        cost = bounded_cents(cost_cents, "cost_cents", maximum=MAX_MONEY_CENTS)
        # Only proof/inspection resets the proof clock; a service or repair
        # leaves the existing proof due date standing.
        next_due = day + timedelta(days=PROOF_INTERVAL_DAYS) if kind in PROOF_KINDS else None
        status = {
            "returned_to_service": "in_store",
            "quarantined": "quarantined",
        }[outcome]
        cursor = conn.execute(
            "INSERT INTO weapon_maintenance (weapon_id, kind, performed_on,"
            " performed_by, outcome, cost_cents, next_due_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                weapon["id"],
                kind,
                day.isoformat(),
                clean_text(performed_by, "performed_by", max_length=120),
                outcome,
                cost,
                next_due.isoformat() if next_due else None,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        maintenance_id = int(cursor.lastrowid or 0)
        conn.execute(
            "UPDATE stage_weapons SET status = ?,"
            " proof_due_on = COALESCE(?, proof_due_on),"
            " last_maintained_on = ? WHERE id = ?",
            (status, next_due.isoformat() if next_due else None, day.isoformat(), weapon["id"]),
        )
        audit.record(
            conn,
            actor,
            "armoury.maintenance_record",
            "weapon_maintenance",
            maintenance_id,
            {"weapon": weapon["code"], "kind": kind, "outcome": outcome},
        )
    return _maintenance_view(conn, maintenance_id)


def list_maintenance(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """List a weapon's maintenance history."""
    weapon = get_weapon(conn, code)
    return _list(
        conn,
        "weapon_maintenance",
        ["weapon_id = ?"],
        [weapon["id"]],
        "performed_on DESC, id DESC",
        lambda i: _maintenance_view(conn, i),
    )


# -------------------------------------------------------------------- reports


def stock_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Blank stock reconciliation per lot, with stock value."""
    return [
        {
            "lot_code": lot["code"],
            "calibre": lot["calibre"],
            "status": lot["status"],
            "received": lot["quantity_received"],
            "issued_total": lot["issued_total"],
            "fired_total": lot["fired_total"],
            "misfired_total": lot["misfired_total"],
            "returned_total": lot["returned_total"],
            "outstanding": lot["outstanding"],
            "lost_total": lot["lost_total"],
            "written_off": lot["written_off"],
            "available": lot["available"],
            "expires_on": lot["expires_on"],
            "stock_value_cents": lot["stock_value_cents"],
        }
        for lot in list_lots(conn)
    ]


def calibre_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Blank stock reconciliation totalled per calibre."""
    totals: dict[str, dict[str, Any]] = {}
    for lot in stock_report(conn):
        row = totals.setdefault(
            str(lot["calibre"]),
            {
                "calibre": lot["calibre"],
                "lots": 0,
                "received": 0,
                "fired_total": 0,
                "misfired_total": 0,
                "outstanding": 0,
                "lost_total": 0,
                "written_off": 0,
                "available": 0,
                "stock_value_cents": 0,
            },
        )
        row["lots"] += 1
        for key in (
            "received",
            "fired_total",
            "misfired_total",
            "outstanding",
            "lost_total",
            "written_off",
            "available",
            "stock_value_cents",
        ):
            row[key] += int(lot[key])
    return [totals[calibre] for calibre in sorted(totals)]


def overdue_report(conn: sqlite3.Connection, *, at: str) -> list[dict[str, Any]]:
    """Custody still out past its due-back time, worst first."""
    moment = parse_datetime(at, "at")
    rows = list_custody(conn, overdue_at=at)
    result = []
    for row in rows:
        due = parse_datetime(str(row["due_back_at"]), "due_back_at")
        result.append(
            {
                "custody_id": row["id"],
                "weapon_code": row["weapon_code"],
                "holder_code": row["holder_code"],
                "issued_at": row["issued_at"],
                "due_back_at": row["due_back_at"],
                "overdue_minutes": int((moment - due).total_seconds()) // 60,
                "blanks_issued": row["blanks_issued"],
            }
        )
    result.sort(key=lambda r: -int(r["overdue_minutes"]))
    return result


def expiry_horizon(
    conn: sqlite3.Connection, *, on: str, within_days: int = 180
) -> list[dict[str, Any]]:
    """Certificates, proof dates, inspections and lots expiring soon."""
    day = parse_date(on, "on")
    horizon = day + timedelta(days=bounded_int(within_days, "within_days", minimum=0, maximum=3650))
    entries: list[dict[str, Any]] = []

    def add(kind: str, label: str, expires: str) -> None:
        expires_day = parse_date(expires, "expires_on")
        entries.append(
            {
                "kind": kind,
                "label": label,
                "expires_on": expires,
                "days_until_expiry": (expires_day - day).days,
                "expired": expires_day < day,
            }
        )

    for armourer in list_armourers(conn, status="active"):
        if armourer["expires_on"] <= horizon.isoformat():
            add("armourer_certificate", str(armourer["code"]), str(armourer["expires_on"]))
    for weapon in list_weapons(conn):
        if weapon["status"] in ("decommissioned", "lost"):
            continue
        if weapon["proof_due_on"] and weapon["proof_due_on"] <= horizon.isoformat():
            add("weapon_proof", str(weapon["code"]), str(weapon["proof_due_on"]))
    for store in list_stores(conn):
        if store["status"] == "closed":
            continue
        if store["inspection_due_on"] and (store["inspection_due_on"] <= horizon.isoformat()):
            add("store_inspection", str(store["code"]), str(store["inspection_due_on"]))
    for lot in list_lots(conn, status="in_stock"):
        if lot["expires_on"] <= horizon.isoformat():
            add("blank_lot", str(lot["code"]), str(lot["expires_on"]))
    entries.sort(key=lambda e: (str(e["expires_on"]), str(e["kind"])))
    return entries


def weapon_history(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """A weapon with its custody, incident and maintenance history."""
    weapon = get_weapon(conn, code)
    return {
        "weapon": weapon,
        "custody": list_custody(conn, weapon_code=code),
        "incidents": list_incidents(conn, weapon_code=code),
        "maintenance": list_maintenance(conn, code),
    }
