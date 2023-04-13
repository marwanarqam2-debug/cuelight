"""Lighting rig and patch: fixtures, positions, DMX and dimmer loads.

The cue module calls cues; this module is the physical rig behind
them. **Positions** are the hanging points of a stage (FOH bar, LX
bars, booms, ladders, floor) each with a fixture capacity and a safe
working load in grams. **Fixtures** are the lantern stock: type,
wattage, weight, DMX footprint in channels, and a status
(available / faulty / retired). A **rig item** hangs one fixture in
one position for one production, with a channel number, a DMX
universe and start address, an optional dimmer circuit, a colour and
a purpose ("Act 1 key light").

The rules are the ones that bite in a real rigging session:

- a fixture can only be rigged once per production, and faulty or
  retired fixtures cannot be rigged at all;
- channel numbers are unique within a production;
- DMX footprints must fit inside 1..512 and may not overlap another
  fixture in the same universe of the same production;
- a position may not exceed its fixture capacity or its safe load;
- a dimmer circuit's connected load (watts at the circuit voltage)
  may not exceed its amp rating derated to 80% for continuous load;
- focus checks are recorded per rig item; the rig report lists
  unpatched, unfocused and faulty-but-rigged items before the
  plotting session finds them the hard way.

Patch sheet and channel list reports come out in the order the
electricians ask for them.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from cuelight import audit, productions, venues
from cuelight.db import mutate, rows_list
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date

POSITION_KINDS = ("foh_bar", "lx_bar", "boom", "ladder", "floor", "practical", "other")
FIXTURE_TYPES = (
    "profile",
    "fresnel",
    "par",
    "led_wash",
    "led_profile",
    "moving_head",
    "cyc",
    "followspot",
    "practical",
    "other",
)
FIXTURE_STATUSES = ("available", "faulty", "retired")
DMX_UNIVERSE_SIZE = 512
DERATE_BP = 8000  # circuits loaded to at most 80% of rating


def _choice(value: str, allowed: tuple[str, ...], field: str) -> str:
    if value not in allowed:
        raise ValidationError(f"{field} must be one of: {', '.join(allowed)}", code="bad_choice")
    return value


# ---------------------------------------------------------------- positions


def _position_row(
    conn: sqlite3.Connection, venue_code: str, stage_code: str, code: str
) -> dict[str, Any]:
    stage = venues.get_stage(conn, venue_code, stage_code)
    row = conn.execute(
        "SELECT p.*, s.code AS stage_code, v.code AS venue_code FROM rig_positions p"
        " JOIN stages s ON s.id = p.stage_id JOIN venues v ON v.id = s.venue_id"
        " WHERE p.stage_id = ? AND p.code = ?",
        (stage["id"], clean_code(code, "position code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"rig position {code} not found", code="position_not_found")
    return dict(row)


def add_position(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stage_code: str,
    *,
    code: str,
    name: str,
    kind: str = "lx_bar",
    capacity: int = 0,
    max_load_grams: int = 0,
) -> dict[str, Any]:
    """Add a hanging position to a stage (0 capacity/load = unlimited)."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    position_code = clean_code(code, "position code")
    _choice(kind, POSITION_KINDS, "kind")
    bounded_int(capacity, "capacity", minimum=0, maximum=500)
    bounded_int(max_load_grams, "max_load_grams", minimum=0, maximum=10_000_000)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM rig_positions WHERE stage_id = ? AND code = ?",
            (stage["id"], position_code),
        ).fetchone():
            raise ConflictError(f"position {position_code} already exists", code="position_exists")
        cursor = conn.execute(
            "INSERT INTO rig_positions (stage_id, code, name, kind, capacity,"
            " max_load_grams) VALUES (?, ?, ?, ?, ?, ?)",
            (
                stage["id"],
                position_code,
                clean_text(name, "name"),
                kind,
                capacity,
                max_load_grams,
            ),
        )
        audit.record(
            conn,
            actor,
            "rig.position_add",
            "rig_position",
            int(cursor.lastrowid or 0),
            {"stage": stage_code, "code": position_code},
        )
    return _position_row(conn, venue_code, stage_code, position_code)


def list_positions(
    conn: sqlite3.Connection, venue_code: str, stage_code: str
) -> list[dict[str, Any]]:
    """Positions on a stage."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    return rows_list(
        conn.execute(
            "SELECT p.*, s.code AS stage_code, v.code AS venue_code FROM rig_positions p"
            " JOIN stages s ON s.id = p.stage_id JOIN venues v ON v.id = s.venue_id"
            " WHERE p.stage_id = ? ORDER BY p.code",
            (stage["id"],),
        ).fetchall()
    )


# ----------------------------------------------------------------- fixtures


def _fixture_row(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM fixtures WHERE code = ?", (clean_code(code, "fixture code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"fixture {code} not found", code="fixture_not_found")
    return dict(row)


def add_fixture(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    fixture_type: str,
    wattage: int,
    weight_grams: int = 0,
    dmx_footprint: int = 1,
    make_model: str = "",
) -> dict[str, Any]:
    """Add a lantern to the fixture stock."""
    fixture_code = clean_code(code, "fixture code")
    _choice(fixture_type, FIXTURE_TYPES, "fixture_type")
    bounded_int(wattage, "wattage", minimum=1, maximum=20_000)
    bounded_int(weight_grams, "weight_grams", minimum=0, maximum=500_000)
    bounded_int(dmx_footprint, "dmx_footprint", minimum=1, maximum=DMX_UNIVERSE_SIZE)
    with mutate(conn):
        if conn.execute("SELECT id FROM fixtures WHERE code = ?", (fixture_code,)).fetchone():
            raise ConflictError(f"fixture {fixture_code} already exists", code="fixture_exists")
        cursor = conn.execute(
            "INSERT INTO fixtures (code, fixture_type, wattage, weight_grams,"
            " dmx_footprint, make_model) VALUES (?, ?, ?, ?, ?, ?)",
            (
                fixture_code,
                fixture_type,
                wattage,
                weight_grams,
                dmx_footprint,
                clean_text(make_model, "make_model", allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "rig.fixture_add",
            "fixture",
            int(cursor.lastrowid or 0),
            {"code": fixture_code, "type": fixture_type},
        )
    return _fixture_row(conn, fixture_code)


def set_fixture_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str, *, note: str = ""
) -> dict[str, Any]:
    """Mark a fixture available, faulty or retired."""
    _choice(status, FIXTURE_STATUSES, "status")
    fixture = _fixture_row(conn, code)
    with mutate(conn):
        conn.execute(
            "UPDATE fixtures SET status = ?, status_note = ? WHERE id = ?",
            (status, clean_text(note, "note", max_length=500, allow_empty=True), fixture["id"]),
        )
        audit.record(
            conn,
            actor,
            "rig.fixture_status",
            "fixture",
            int(fixture["id"]),
            {"code": fixture["code"], "status": status},
        )
    return _fixture_row(conn, code)


def list_fixtures(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Fixture stock, optionally by status."""
    query = "SELECT * FROM fixtures"
    params: list[Any] = []
    if status is not None:
        query += " WHERE status = ?"
        params.append(_choice(status, FIXTURE_STATUSES, "status"))
    query += " ORDER BY code"
    return rows_list(conn.execute(query, params).fetchall())


# ----------------------------------------------------------------- circuits


def _circuit_row(
    conn: sqlite3.Connection, venue_code: str, stage_code: str, code: str
) -> dict[str, Any]:
    stage = venues.get_stage(conn, venue_code, stage_code)
    row = conn.execute(
        "SELECT c.*, s.code AS stage_code, v.code AS venue_code FROM dimmer_circuits c"
        " JOIN stages s ON s.id = c.stage_id JOIN venues v ON v.id = s.venue_id"
        " WHERE c.stage_id = ? AND c.code = ?",
        (stage["id"], clean_code(code, "circuit code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"dimmer circuit {code} not found", code="circuit_not_found")
    return dict(row)


def add_circuit(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stage_code: str,
    *,
    code: str,
    amp_rating: int,
    voltage: int = 230,
) -> dict[str, Any]:
    """Add a dimmer circuit to a stage."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    circuit_code = clean_code(code, "circuit code")
    bounded_int(amp_rating, "amp_rating", minimum=1, maximum=400)
    bounded_int(voltage, "voltage", minimum=50, maximum=500)
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM dimmer_circuits WHERE stage_id = ? AND code = ?",
            (stage["id"], circuit_code),
        ).fetchone():
            raise ConflictError(f"circuit {circuit_code} already exists", code="circuit_exists")
        cursor = conn.execute(
            "INSERT INTO dimmer_circuits (stage_id, code, amp_rating, voltage)"
            " VALUES (?, ?, ?, ?)",
            (stage["id"], circuit_code, amp_rating, voltage),
        )
        audit.record(
            conn,
            actor,
            "rig.circuit_add",
            "dimmer_circuit",
            int(cursor.lastrowid or 0),
            {"stage": stage_code, "code": circuit_code},
        )
    return _circuit_row(conn, venue_code, stage_code, circuit_code)


def circuit_capacity_watts(circuit: dict[str, Any]) -> int:
    """Usable watts: rating x voltage derated to 80%."""
    return int(circuit["amp_rating"]) * int(circuit["voltage"]) * DERATE_BP // 10_000


def _circuit_load(conn: sqlite3.Connection, circuit_id: int) -> int:
    return int(
        conn.execute(
            "SELECT COALESCE(SUM(f.wattage), 0) AS watts FROM rig_items r"
            " JOIN fixtures f ON f.id = r.fixture_id WHERE r.circuit_id = ?",
            (circuit_id,),
        ).fetchone()["watts"]
    )


# ---------------------------------------------------------------- rig items


def _item_view(conn: sqlite3.Connection, item_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, pr.code AS production_code, f.code AS fixture_code,"
        " f.fixture_type, f.wattage, f.weight_grams, f.dmx_footprint,"
        " f.status AS fixture_status, p.code AS position_code,"
        " c.code AS circuit_code"
        " FROM rig_items r JOIN productions pr ON pr.id = r.production_id"
        " JOIN fixtures f ON f.id = r.fixture_id"
        " JOIN rig_positions p ON p.id = r.position_id"
        " LEFT JOIN dimmer_circuits c ON c.id = r.circuit_id"
        " WHERE r.id = ?",
        (item_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"rig item {item_id} not found", code="rig_item_not_found")
    view = dict(row)
    if view["dmx_address"] is not None:
        view["dmx_end"] = int(view["dmx_address"]) + int(view["dmx_footprint"]) - 1
    else:
        view["dmx_end"] = None
    return view


def _item_by_channel(
    conn: sqlite3.Connection, production_code: str, channel: int
) -> dict[str, Any]:
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM rig_items WHERE production_id = ? AND channel = ?",
        (production["id"], channel),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"channel {channel} not rigged for {production_code}", code="channel_not_found"
        )
    return _item_view(conn, int(row["id"]))


def rig_fixture(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    venue_code: str,
    stage_code: str,
    *,
    fixture: str,
    position: str,
    channel: int,
    universe: int = 1,
    dmx_address: int | None = None,
    circuit: str = "",
    colour: str = "",
    purpose: str = "",
) -> dict[str, Any]:
    """Hang and patch one fixture for a production, enforcing rig rules."""
    production = productions.get_production(conn, production_code)
    fixture_row = _fixture_row(conn, fixture)
    position_row = _position_row(conn, venue_code, stage_code, position)
    bounded_int(channel, "channel", minimum=1, maximum=10_000)
    bounded_int(universe, "universe", minimum=1, maximum=64)
    if fixture_row["status"] != "available":
        raise StateError(
            f"fixture {fixture_row['code']} is {fixture_row['status']}",
            code="fixture_unavailable",
        )
    circuit_row: dict[str, Any] | None = None
    if circuit:
        circuit_row = _circuit_row(conn, venue_code, stage_code, circuit)
    footprint = int(fixture_row["dmx_footprint"])
    if dmx_address is not None:
        bounded_int(dmx_address, "dmx_address", minimum=1, maximum=DMX_UNIVERSE_SIZE)
        if dmx_address + footprint - 1 > DMX_UNIVERSE_SIZE:
            raise ValidationError(
                f"footprint {footprint} at address {dmx_address} overruns the universe",
                code="dmx_overrun",
            )
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM rig_items WHERE production_id = ? AND fixture_id = ?",
            (production["id"], fixture_row["id"]),
        ).fetchone():
            raise ConflictError(
                f"fixture {fixture_row['code']} already rigged for {production_code}",
                code="fixture_already_rigged",
            )
        if conn.execute(
            "SELECT id FROM rig_items WHERE production_id = ? AND channel = ?",
            (production["id"], channel),
        ).fetchone():
            raise ConflictError(
                f"channel {channel} already used in {production_code}",
                code="channel_in_use",
            )
        if dmx_address is not None:
            clash = conn.execute(
                "SELECT r.channel, r.dmx_address, f.dmx_footprint FROM rig_items r"
                " JOIN fixtures f ON f.id = r.fixture_id"
                " WHERE r.production_id = ? AND r.universe = ?"
                " AND r.dmx_address IS NOT NULL"
                " AND r.dmx_address <= ? AND r.dmx_address + f.dmx_footprint - 1 >= ?",
                (
                    production["id"],
                    universe,
                    dmx_address + footprint - 1,
                    dmx_address,
                ),
            ).fetchone()
            if clash is not None:
                raise ConflictError(
                    f"DMX {universe}/{dmx_address} overlaps channel {clash['channel']}"
                    f" at {universe}/{clash['dmx_address']}",
                    code="dmx_overlap",
                )
        hung = conn.execute(
            "SELECT COUNT(*) AS n, COALESCE(SUM(f.weight_grams), 0) AS grams"
            " FROM rig_items r JOIN fixtures f ON f.id = r.fixture_id"
            " WHERE r.production_id = ? AND r.position_id = ?",
            (production["id"], position_row["id"]),
        ).fetchone()
        if position_row["capacity"] and int(hung["n"]) >= int(position_row["capacity"]):
            raise ConflictError(
                f"position {position_row['code']} is at capacity" f" {position_row['capacity']}",
                code="position_full",
            )
        if position_row["max_load_grams"] and (
            int(hung["grams"]) + int(fixture_row["weight_grams"])
            > int(position_row["max_load_grams"])
        ):
            raise ConflictError(
                f"position {position_row['code']} safe load"
                f" {position_row['max_load_grams']}g would be exceeded",
                code="position_overloaded",
            )
        if circuit_row is not None:
            load = _circuit_load(conn, int(circuit_row["id"]))
            capacity = circuit_capacity_watts(circuit_row)
            if load + int(fixture_row["wattage"]) > capacity:
                raise ConflictError(
                    f"circuit {circuit_row['code']} usable {capacity}W"
                    f" (80% of {circuit_row['amp_rating']}A), already {load}W",
                    code="circuit_overloaded",
                )
        cursor = conn.execute(
            "INSERT INTO rig_items (production_id, fixture_id, position_id,"
            " channel, universe, dmx_address, circuit_id, colour, purpose)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                fixture_row["id"],
                position_row["id"],
                channel,
                universe,
                dmx_address,
                int(circuit_row["id"]) if circuit_row else None,
                clean_text(colour, "colour", max_length=60, allow_empty=True),
                clean_text(purpose, "purpose", max_length=200, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "rig.rig",
            "rig_item",
            int(cursor.lastrowid or 0),
            {"production": production_code, "fixture": fixture_row["code"], "channel": channel},
        )
        item_id = int(cursor.lastrowid or 0)
    return _item_view(conn, item_id)


def unrig(conn: sqlite3.Connection, actor: str, production_code: str, channel: int) -> None:
    """Take a channel down (fixture returns to stock for this production)."""
    item = _item_by_channel(conn, production_code, channel)
    with mutate(conn):
        conn.execute("DELETE FROM rig_focus_checks WHERE rig_item_id = ?", (item["id"],))
        conn.execute("DELETE FROM rig_items WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            "rig.unrig",
            "rig_item",
            int(item["id"]),
            {"production": production_code, "channel": channel, "fixture": item["fixture_code"]},
        )


def list_rig(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """Channel list for a production, in channel order."""
    production = productions.get_production(conn, production_code)
    ids = conn.execute(
        "SELECT id FROM rig_items WHERE production_id = ? ORDER BY channel",
        (production["id"],),
    ).fetchall()
    return [_item_view(conn, int(row["id"])) for row in ids]


def patch_sheet(conn: sqlite3.Connection, production_code: str) -> list[dict[str, Any]]:
    """Patched items in universe/address order; unpatched last."""
    items = list_rig(conn, production_code)
    return sorted(
        items,
        key=lambda i: (
            i["dmx_address"] is None,
            int(i["universe"]),
            int(i["dmx_address"] or 0),
            int(i["channel"]),
        ),
    )


def record_focus_check(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel: int,
    *,
    checked_on: str,
    result: str = "ok",
    note: str = "",
) -> dict[str, Any]:
    """Record a focus check; a faulty result flags the fixture."""
    _choice(result, ("ok", "adjusted", "faulty"), "result")
    when = parse_date(checked_on, "checked_on")
    item = _item_by_channel(conn, production_code, channel)
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO rig_focus_checks (rig_item_id, checked_on, result, note,"
            " checked_by) VALUES (?, ?, ?, ?, ?)",
            (
                item["id"],
                when.isoformat(),
                result,
                clean_text(note, "note", max_length=500, allow_empty=True),
                actor,
            ),
        )
        if result == "faulty":
            conn.execute(
                "UPDATE fixtures SET status = 'faulty', status_note = ? WHERE id = ?",
                (
                    clean_text(note, "note", max_length=500, allow_empty=True)
                    or "fault found at focus check",
                    item["fixture_id"],
                ),
            )
        audit.record(
            conn,
            actor,
            "rig.focus_check",
            "rig_item",
            int(item["id"]),
            {"production": production_code, "channel": channel, "result": result},
        )
        check_id = int(cursor.lastrowid or 0)
    row = conn.execute("SELECT * FROM rig_focus_checks WHERE id = ?", (check_id,)).fetchone()
    return dict(row)


def rig_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Rig readiness: counts, problems, position and circuit loads."""
    production = productions.get_production(conn, production_code)
    items = list_rig(conn, production_code)
    checked = {
        int(row["rig_item_id"])
        for row in conn.execute(
            "SELECT DISTINCT fc.rig_item_id FROM rig_focus_checks fc"
            " JOIN rig_items r ON r.id = fc.rig_item_id WHERE r.production_id = ?"
            " AND fc.result IN ('ok', 'adjusted')",
            (production["id"],),
        ).fetchall()
    }
    positions = rows_list(
        conn.execute(
            "SELECT p.code AS position_code, p.capacity, p.max_load_grams,"
            " COUNT(r.id) AS hung, COALESCE(SUM(f.weight_grams), 0) AS load_grams"
            " FROM rig_items r JOIN rig_positions p ON p.id = r.position_id"
            " JOIN fixtures f ON f.id = r.fixture_id"
            " WHERE r.production_id = ? GROUP BY p.code, p.capacity, p.max_load_grams"
            " ORDER BY p.code",
            (production["id"],),
        ).fetchall()
    )
    circuits = []
    for row in conn.execute(
        "SELECT DISTINCT c.* FROM dimmer_circuits c JOIN rig_items r"
        " ON r.circuit_id = c.id WHERE r.production_id = ? ORDER BY c.code",
        (production["id"],),
    ).fetchall():
        circuit = dict(row)
        load = _circuit_load(conn, int(circuit["id"]))
        capacity = circuit_capacity_watts(circuit)
        circuits.append(
            {
                "circuit_code": circuit["code"],
                "amp_rating": circuit["amp_rating"],
                "voltage": circuit["voltage"],
                "load_watts": load,
                "usable_watts": capacity,
                "headroom_watts": capacity - load,
                "load_bp": load * 10_000 // capacity if capacity else 0,
            }
        )
    universes: dict[int, int] = {}
    for item in items:
        if item["dmx_address"] is not None:
            universes[int(item["universe"])] = universes.get(int(item["universe"]), 0) + int(
                item["dmx_footprint"]
            )
    return {
        "production_code": production["code"],
        "channels": len(items),
        "unpatched": [i["channel"] for i in items if i["dmx_address"] is None],
        "unfocused": [i["channel"] for i in items if int(i["id"]) not in checked],
        "faulty_rigged": [i["channel"] for i in items if i["fixture_status"] == "faulty"],
        "total_watts": sum(int(i["wattage"]) for i in items),
        "positions": positions,
        "circuits": circuits,
        "dmx_used": {str(u): used for u, used in sorted(universes.items())},
    }
