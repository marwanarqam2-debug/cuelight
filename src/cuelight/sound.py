"""Sound and RF: channel plot, wireless packs, frequency coordination.

A production's **channel plot** is the list of desk inputs it needs:
wireless mics on performers, wired mics, playback, instruments, DIs
and comms. Wireless channels are the hard part. Each one draws a
physical **pack** from a venue's stock and a carrier frequency, and
the frequencies are coordinated, not just listed:

* two live carriers in one production sit at least 400 kHz apart;
* no third-order intermodulation product (``2f1 - f2``) may land
  within that spacing of another live carrier -- the classic way a
  clean-looking plot still crackles;
* a pack is one physical object, so it serves one live channel at a
  time across every production, and a performer wears one primary
  wireless channel per production.

Channels walk ``planned -> patched -> soundchecked -> live`` (with
``failed`` and ``retired`` exits). ``soundchecked`` is earned, not
declared: a per-performance **check** records battery and RF level,
a pass needs at least half a battery and a usable signal, and a
fail knocks the channel back to ``failed``. Quick-change
**handoffs** pass a pack from performer to performer mid-show; they
form a chain that must be continuous and completed in order.
**Faults** block a channel from going live until resolved in
writing. Reports give the RF plan, the channel plot and a
per-performance readiness verdict naming every blocker.
"""

from __future__ import annotations

import sqlite3
from itertools import pairwise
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
    parse_datetime,
)
from cuelight.validation import (
    choice as _choice,
)

PACK_BANDS = ("uhf", "vhf", "dect", "ism_2g4", "ism_5g8")
PACK_STATUSES = ("available", "maintenance", "retired")
CHANNEL_KINDS = ("wireless_mic", "wired_mic", "playback", "instrument", "di", "comms", "spare")
CHANNEL_STATUSES = ("planned", "patched", "soundchecked", "live", "failed", "retired")
CHANNEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("patched", "retired"),
    "patched": ("failed", "retired"),
    "soundchecked": ("live", "failed", "retired"),
    "live": ("failed", "retired"),
    "failed": ("patched", "retired"),
    "retired": (),
}
CHECK_RESULTS = ("pass", "fail")
HANDOFF_STATUSES = ("planned", "done", "cancelled")
FAULT_SEVERITIES = ("low", "medium", "high", "critical")
# Minimum carrier spacing for coordinated wireless, in kHz.
MIN_SPACING_KHZ = 400
# A passing soundcheck needs this much battery and this RF level.
MIN_BATTERY_PERCENT = 50
MIN_RF_DBM = -95


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT id, production_id, starts_at, status FROM performances WHERE id = ?",
        (performance_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"performance #{performance_id} does not exist", code="performance_not_found"
        )
    result = row_dict(row)
    result = require_not_none(result, "result")
    return result


# --------------------------------------------------------------------- packs


def _pack_view(conn: sqlite3.Connection, pack_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT p.*, v.code AS venue_code,
               (SELECT c.code FROM sound_channels c
                 WHERE c.pack_id = p.id AND c.status != 'retired'
                 ORDER BY c.id LIMIT 1) AS assigned_channel,
               (SELECT pr.code FROM sound_channels c
                  JOIN productions pr ON pr.id = c.production_id
                 WHERE c.pack_id = p.id AND c.status != 'retired'
                 ORDER BY c.id LIMIT 1) AS assigned_production
          FROM sound_packs p
          JOIN venues v ON v.id = p.venue_id
         WHERE p.id = ?
        """,
        (pack_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sound pack #{pack_id} does not exist", code="pack_not_found")
    return view


def get_pack(conn: sqlite3.Connection, venue_code: str, pack_code: str) -> dict[str, Any]:
    """Fetch one wireless pack by venue + code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM sound_packs WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(pack_code, "pack code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"sound pack {pack_code} does not exist at {venue['code']}", code="pack_not_found"
        )
    return _pack_view(conn, int(row["id"]))


def add_pack(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    serial: str,
    band: str,
    freq_min_khz: int,
    freq_max_khz: int,
    hire_cents_per_week: int = 0,
) -> dict[str, Any]:
    """Register a wireless pack in a venue's stock."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        code = clean_code(code, "pack code")
        band = _choice(band, PACK_BANDS, "band")
        freq_min_khz = bounded_int(freq_min_khz, "freq_min_khz", minimum=10_000, maximum=6_000_000)
        freq_max_khz = bounded_int(freq_max_khz, "freq_max_khz", minimum=10_000, maximum=6_000_000)
        if freq_max_khz <= freq_min_khz:
            raise ValidationError("freq_max_khz must exceed freq_min_khz", code="bad_freq_range")
        hire_cents_per_week = bounded_int(
            hire_cents_per_week, "hire_cents_per_week", minimum=0, maximum=10_000_000
        )
        serial = clean_text(serial, "serial", max_length=60)
        if conn.execute("SELECT 1 FROM sound_packs WHERE serial = ?", (serial,)).fetchone():
            raise ConflictError(
                f"pack serial {serial} is already recorded", code="duplicate_serial"
            )
        if conn.execute(
            "SELECT 1 FROM sound_packs WHERE venue_id = ? AND code = ?", (venue["id"], code)
        ).fetchone():
            raise ConflictError(
                f"pack {code} already exists at {venue['code']}", code="duplicate_pack"
            )
        cursor = conn.execute(
            "INSERT INTO sound_packs (venue_id, code, serial, band, freq_min_khz,"
            " freq_max_khz, hire_cents_per_week) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (venue["id"], code, serial, band, freq_min_khz, freq_max_khz, hire_cents_per_week),
        )
        pack_id = int(cursor.lastrowid or 0)
        audit.record(conn, actor, "sound.pack_add", "sound_pack", pack_id, {"code": code})
    return _pack_view(conn, pack_id)


def set_pack_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, pack_code: str, *, status: str
) -> dict[str, Any]:
    """Send a pack to maintenance or retire it; assigned packs stay put."""
    status = _choice(status, PACK_STATUSES, "status")
    with mutate(conn):
        pack = get_pack(conn, venue_code, pack_code)
        if pack["status"] == status:
            raise StateError(f"pack {pack['code']} is already {status}", code="bad_transition")
        if pack["status"] == "retired":
            raise StateError(f"pack {pack['code']} is retired", code="bad_transition")
        if status != "available" and pack["assigned_channel"] is not None:
            raise StateError(
                f"pack {pack['code']} is assigned to channel {pack['assigned_channel']}"
                f" on {pack['assigned_production']}; retire that channel first",
                code="pack_assigned",
            )
        conn.execute("UPDATE sound_packs SET status = ? WHERE id = ?", (status, pack["id"]))
        audit.record(
            conn, actor, "sound.pack_status", "sound_pack", int(pack["id"]), {"status": status}
        )
    return _pack_view(conn, int(pack["id"]))


def list_packs(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List wireless packs with their current assignment."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("p.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("p.status = ?")
        params.append(_choice(status, PACK_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT p.id FROM sound_packs p {where} ORDER BY p.code", params
    ).fetchall()
    return [_pack_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ channels


def _channel_view(conn: sqlite3.Connection, channel_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, pr.code AS production_code, pr.title AS production_title,
               pe.code AS person_code, pe.name AS person_name,
               r.code AS role_code,
               pk.code AS pack_code, pk.serial AS pack_serial, pk.band AS pack_band,
               v.code AS pack_venue_code,
               (SELECT COUNT(*) FROM sound_faults f
                 WHERE f.channel_id = c.id AND f.resolved_at IS NULL) AS open_faults,
               (SELECT COUNT(*) FROM sound_checks k
                 WHERE k.channel_id = c.id) AS checks,
               (SELECT COUNT(*) FROM sound_handoffs h
                 WHERE h.channel_id = c.id AND h.status = 'planned') AS planned_handoffs
          FROM sound_channels c
          JOIN productions pr ON pr.id = c.production_id
          LEFT JOIN people pe ON pe.id = c.person_id
          LEFT JOIN roles r ON r.id = c.role_id
          LEFT JOIN sound_packs pk ON pk.id = c.pack_id
          LEFT JOIN venues v ON v.id = pk.venue_id
         WHERE c.id = ?
        """,
        (channel_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sound channel #{channel_id} does not exist", code="channel_not_found")
    return view


def get_channel(
    conn: sqlite3.Connection, production_code: str, channel_code: str
) -> dict[str, Any]:
    """Fetch one channel by production + code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM sound_channels WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(channel_code, "channel code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"channel {channel_code} does not exist on {production['code']}",
            code="channel_not_found",
        )
    return _channel_view(conn, int(row["id"]))


def _live_frequencies(
    conn: sqlite3.Connection, production_id: int, *, exclude_channel_id: int | None = None
) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, code, frequency_khz FROM sound_channels"
        " WHERE production_id = ? AND frequency_khz IS NOT NULL AND status != 'retired'"
        " ORDER BY frequency_khz",
        (production_id,),
    ).fetchall()
    return [row for row in rows_list(rows) if row["id"] != exclude_channel_id]


def check_frequency(
    conn: sqlite3.Connection,
    production_id: int,
    frequency_khz: int,
    *,
    exclude_channel_id: int | None = None,
) -> None:
    """Refuse a carrier that clashes with the production's RF plan.

    Two rules: minimum spacing against every live carrier, and no
    third-order intermodulation product (2f1 - f2, for any ordered
    pair including the newcomer) landing within the spacing of a
    third carrier.
    """
    others = _live_frequencies(conn, production_id, exclude_channel_id=exclude_channel_id)
    for other in others:
        gap = abs(frequency_khz - int(other["frequency_khz"]))
        if gap < MIN_SPACING_KHZ:
            raise ConflictError(
                f"{frequency_khz} kHz is only {gap} kHz from channel {other['code']}"
                f" at {other['frequency_khz']} kHz; coordinated carriers sit at"
                f" least {MIN_SPACING_KHZ} kHz apart",
                code="frequency_clash",
            )
    carriers = [(str(o["code"]), int(o["frequency_khz"])) for o in others]
    carriers.append(("new", frequency_khz))
    for code_a, freq_a in carriers:
        for code_b, freq_b in carriers:
            if code_a == code_b:
                continue
            product = 2 * freq_a - freq_b
            for code_c, freq_c in carriers:
                if code_c in (code_a, code_b):
                    continue
                if abs(product - freq_c) < MIN_SPACING_KHZ:
                    raise ConflictError(
                        f"intermodulation product 2x{freq_a} - {freq_b} = {product} kHz"
                        f" lands on channel {code_c} at {freq_c} kHz",
                        code="intermod_clash",
                    )


def _validate_pack_assignment(
    conn: sqlite3.Connection,
    pack: dict[str, Any],
    frequency_khz: int,
    *,
    exclude_channel_id: int | None = None,
) -> None:
    if pack["status"] != "available":
        raise StateError(f"pack {pack['code']} is {pack['status']}", code="pack_unavailable")
    if not int(pack["freq_min_khz"]) <= frequency_khz <= int(pack["freq_max_khz"]):
        raise ValidationError(
            f"{frequency_khz} kHz is outside pack {pack['code']}'s range"
            f" {pack['freq_min_khz']}-{pack['freq_max_khz']} kHz",
            code="frequency_out_of_range",
        )
    row = conn.execute(
        "SELECT c.code, pr.code AS production_code FROM sound_channels c"
        " JOIN productions pr ON pr.id = c.production_id"
        " WHERE c.pack_id = ? AND c.status != 'retired'",
        (pack["id"],),
    ).fetchone()
    if row is not None and exclude_channel_id is None:
        raise ConflictError(
            f"pack {pack['code']} already serves channel {row['code']}"
            f" on {row['production_code']}",
            code="pack_assigned",
        )


def add_channel(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    channel_number: int,
    label: str,
    kind: str,
    person_code: str | None = None,
    role_code: str | None = None,
    venue_code: str | None = None,
    pack_code: str | None = None,
    frequency_khz: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Add one input to a production's channel plot.

    Wireless channels need a pack and a coordinated frequency;
    wired kinds take neither. A performer wears one primary
    wireless channel per production, and a role is miked once.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "channel code")
        kind = _choice(kind, CHANNEL_KINDS, "kind")
        channel_number = bounded_int(channel_number, "channel_number", minimum=1, maximum=512)
        person_id = role_id = pack_id = None
        if person_code is not None:
            person = people.get_person(conn, person_code)
            if person["status"] != "active":
                raise StateError(f"{person['code']} is inactive", code="person_inactive")
            person_id = int(person["id"])
        if role_code is not None:
            role = productions.get_role(conn, production_code, role_code)
            if role["status"] != "active":
                raise StateError(f"role {role['code']} is cut", code="role_cut")
            role_id = int(role["id"])
        if kind == "wireless_mic":
            if venue_code is None or pack_code is None or frequency_khz is None:
                raise ValidationError(
                    "a wireless channel needs a venue, a pack and a frequency",
                    code="pack_required",
                )
            frequency_khz = bounded_int(
                frequency_khz, "frequency_khz", minimum=10_000, maximum=6_000_000
            )
            pack = get_pack(conn, venue_code, pack_code)
            _validate_pack_assignment(conn, pack, frequency_khz)
            check_frequency(conn, int(production["id"]), frequency_khz)
            pack_id = int(pack["id"])
            if (
                person_id is not None
                and conn.execute(
                    "SELECT 1 FROM sound_channels WHERE production_id = ? AND person_id = ?"
                    " AND kind = 'wireless_mic' AND status != 'retired'",
                    (production["id"], person_id),
                ).fetchone()
            ):
                raise ConflictError(
                    f"{person_code} already wears a wireless channel on {production['code']}",
                    code="person_already_miked",
                )
            if (
                role_id is not None
                and conn.execute(
                    "SELECT 1 FROM sound_channels WHERE production_id = ? AND role_id = ?"
                    " AND kind = 'wireless_mic' AND status != 'retired'",
                    (production["id"], role_id),
                ).fetchone()
            ):
                raise ConflictError(
                    f"role {role_code} is already miked on {production['code']}",
                    code="role_already_miked",
                )
        elif pack_code is not None or frequency_khz is not None:
            raise ValidationError(
                f"a {kind} channel takes no pack or frequency", code="pack_not_allowed"
            )
        if conn.execute(
            "SELECT 1 FROM sound_channels WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"channel {code} already exists on {production['code']}", code="duplicate_channel"
            )
        if conn.execute(
            "SELECT 1 FROM sound_channels WHERE production_id = ? AND channel_number = ?"
            " AND status != 'retired'",
            (production["id"], channel_number),
        ).fetchone():
            raise ConflictError(
                f"desk channel {channel_number} is already plotted on {production['code']}",
                code="duplicate_channel_number",
            )
        cursor = conn.execute(
            "INSERT INTO sound_channels (production_id, code, channel_number, label,"
            " kind, person_id, role_id, pack_id, frequency_khz, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                code,
                channel_number,
                clean_text(label, "label"),
                kind,
                person_id,
                role_id,
                pack_id,
                frequency_khz,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        channel_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sound.channel_add",
            "sound_channel",
            channel_id,
            {"code": code, "kind": kind, "production": production["code"]},
        )
    return _channel_view(conn, channel_id)


def set_channel_status(
    conn: sqlite3.Connection, actor: str, production_code: str, channel_code: str, *, status: str
) -> dict[str, Any]:
    """Patch, take live, fail or retire a channel.

    ``soundchecked`` is earned through a passing check, never set
    directly, and an open fault keeps a channel off the air.
    """
    status = _choice(status, CHANNEL_STATUSES, "status")
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if status == "soundchecked":
            raise StateError(
                "soundchecked is earned by a passing check; record one instead",
                code="bad_transition",
            )
        if status not in CHANNEL_TRANSITIONS[str(channel["status"])]:
            raise StateError(
                f"channel {channel['code']} is {channel['status']}; it cannot become {status}",
                code="bad_transition",
            )
        if status == "live" and int(channel["open_faults"]) > 0:
            raise StateError(
                f"channel {channel['code']} has {channel['open_faults']} open fault(s)",
                code="fault_open",
            )
        if status == "retired" and int(channel["planned_handoffs"]) > 0:
            raise StateError(
                f"channel {channel['code']} still has planned handoffs", code="handoff_planned"
            )
        conn.execute("UPDATE sound_channels SET status = ? WHERE id = ?", (status, channel["id"]))
        audit.record(
            conn,
            actor,
            "sound.channel_status",
            "sound_channel",
            int(channel["id"]),
            {"status": status},
        )
    return _channel_view(conn, int(channel["id"]))


def retune_channel(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel_code: str,
    *,
    frequency_khz: int,
) -> dict[str, Any]:
    """Move a wireless carrier, re-running coordination."""
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if channel["kind"] != "wireless_mic":
            raise StateError(f"channel {channel['code']} is not wireless", code="not_wireless")
        if channel["status"] in ("live", "retired"):
            raise StateError(
                f"channel {channel['code']} is {channel['status']}; retune before it goes live",
                code="bad_transition",
            )
        frequency_khz = bounded_int(
            frequency_khz, "frequency_khz", minimum=10_000, maximum=6_000_000
        )
        pack = _pack_view(conn, int(channel["pack_id"]))
        if not int(pack["freq_min_khz"]) <= frequency_khz <= int(pack["freq_max_khz"]):
            raise ValidationError(
                f"{frequency_khz} kHz is outside pack {pack['code']}'s range",
                code="frequency_out_of_range",
            )
        check_frequency(
            conn,
            int(channel["production_id"]),
            frequency_khz,
            exclude_channel_id=int(channel["id"]),
        )
        conn.execute(
            "UPDATE sound_channels SET frequency_khz = ? WHERE id = ?",
            (frequency_khz, channel["id"]),
        )
        audit.record(
            conn,
            actor,
            "sound.channel_retune",
            "sound_channel",
            int(channel["id"]),
            {"frequency_khz": frequency_khz},
        )
    return _channel_view(conn, int(channel["id"]))


def swap_pack(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel_code: str,
    *,
    venue_code: str,
    pack_code: str,
) -> dict[str, Any]:
    """Put a spare pack on a channel (the old one goes back to stock)."""
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if channel["kind"] != "wireless_mic":
            raise StateError(f"channel {channel['code']} is not wireless", code="not_wireless")
        if channel["status"] == "retired":
            raise StateError(f"channel {channel['code']} is retired", code="bad_transition")
        pack = get_pack(conn, venue_code, pack_code)
        if int(pack["id"]) == int(channel["pack_id"]):
            raise StateError(
                f"pack {pack['code']} is already on this channel", code="bad_transition"
            )
        _validate_pack_assignment(conn, pack, int(channel["frequency_khz"]))
        conn.execute(
            "UPDATE sound_channels SET pack_id = ? WHERE id = ?", (pack["id"], channel["id"])
        )
        audit.record(
            conn,
            actor,
            "sound.channel_swap_pack",
            "sound_channel",
            int(channel["id"]),
            {"pack": pack["code"]},
        )
    return _channel_view(conn, int(channel["id"]))


def list_channels(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """List channels by production then desk number."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, CHANNEL_STATUSES, "status"))
    if kind is not None:
        clauses.append("c.kind = ?")
        params.append(_choice(kind, CHANNEL_KINDS, "kind"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.id FROM sound_channels c
          JOIN productions pr ON pr.id = c.production_id {where}
         ORDER BY pr.code, c.channel_number, c.code
        """,
        params,
    ).fetchall()
    return [_channel_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- checks


def _check_view(conn: sqlite3.Connection, check_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT k.*, c.code AS channel_code, pr.code AS production_code,
               pe.code AS checked_by_code, pf.starts_at AS performance_starts_at
          FROM sound_checks k
          JOIN sound_channels c ON c.id = k.channel_id
          JOIN productions pr ON pr.id = c.production_id
          JOIN people pe ON pe.id = k.checked_by_person_id
          JOIN performances pf ON pf.id = k.performance_id
         WHERE k.id = ?
        """,
        (check_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sound check #{check_id} does not exist", code="check_not_found")
    return view


def record_check(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel_code: str,
    *,
    performance_id: int,
    checked_by_code: str,
    checked_at: str,
    result: str,
    battery_percent: int | None = None,
    rf_dbm: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record a soundcheck for one channel at one performance.

    A wireless pass needs a battery and RF reading that clear the
    gates, and no open fault; a pass earns ``soundchecked``, a fail
    knocks the channel to ``failed``.
    """
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if channel["status"] in ("planned", "retired"):
            raise StateError(
                f"channel {channel['code']} is {channel['status']}; patch it before checking",
                code="bad_transition",
            )
        result = _choice(result, CHECK_RESULTS, "result")
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(channel["production_id"]):
            raise ValidationError(
                "the performance belongs to a different production", code="performance_mismatch"
            )
        if performance["status"] in ("cancelled", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_final",
            )
        checker = people.get_person(conn, checked_by_code)
        if checker["status"] != "active":
            raise StateError(f"{checker['code']} is inactive", code="person_inactive")
        if battery_percent is not None:
            battery_percent = bounded_int(
                battery_percent, "battery_percent", minimum=0, maximum=100
            )
        if rf_dbm is not None:
            rf_dbm = bounded_int(rf_dbm, "rf_dbm", minimum=-140, maximum=0)
        if channel["kind"] == "wireless_mic" and result == "pass":
            if battery_percent is None or rf_dbm is None:
                raise ValidationError(
                    "a wireless pass needs battery_percent and rf_dbm readings",
                    code="reading_required",
                )
            if battery_percent < MIN_BATTERY_PERCENT:
                raise StateError(
                    f"battery at {battery_percent}% is below the {MIN_BATTERY_PERCENT}%"
                    " gate; swap it and check again",
                    code="battery_low",
                )
            if rf_dbm < MIN_RF_DBM:
                raise StateError(
                    f"RF level {rf_dbm} dBm is below the {MIN_RF_DBM} dBm gate",
                    code="rf_weak",
                )
            if int(channel["open_faults"]) > 0:
                raise StateError(
                    f"channel {channel['code']} has open faults; resolve them first",
                    code="fault_open",
                )
        moment = parse_datetime(checked_at, "checked_at")
        cursor = conn.execute(
            "INSERT INTO sound_checks (channel_id, performance_id,"
            " checked_by_person_id, checked_at, result, battery_percent, rf_dbm, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                channel["id"],
                performance_id,
                checker["id"],
                format_datetime(moment),
                result,
                battery_percent,
                rf_dbm,
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        check_id = int(cursor.lastrowid or 0)
        new_status = "soundchecked" if result == "pass" else "failed"
        if channel["status"] != "live" or result == "fail":
            conn.execute(
                "UPDATE sound_channels SET status = ? WHERE id = ?", (new_status, channel["id"])
            )
        audit.record(
            conn,
            actor,
            "sound.check_record",
            "sound_check",
            check_id,
            {"channel": channel["code"], "result": result},
        )
    return _check_view(conn, check_id)


def list_checks(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    performance_id: int | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """List soundchecks, most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if performance_id is not None:
        clauses.append("k.performance_id = ?")
        params.append(performance_id)
    if result is not None:
        clauses.append("k.result = ?")
        params.append(_choice(result, CHECK_RESULTS, "result"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT k.id FROM sound_checks k
          JOIN sound_channels c ON c.id = k.channel_id {where}
         ORDER BY k.checked_at DESC, k.id DESC
        """,
        params,
    ).fetchall()
    return [_check_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ handoffs


def _handoff_view(conn: sqlite3.Connection, handoff_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT h.*, c.code AS channel_code, pr.code AS production_code,
               pf.code AS from_person_code, pt.code AS to_person_code
          FROM sound_handoffs h
          JOIN sound_channels c ON c.id = h.channel_id
          JOIN productions pr ON pr.id = c.production_id
          JOIN people pf ON pf.id = h.from_person_id
          JOIN people pt ON pt.id = h.to_person_id
         WHERE h.id = ?
        """,
        (handoff_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sound handoff #{handoff_id} does not exist", code="handoff_not_found")
    return view


def add_handoff(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel_code: str,
    *,
    from_person_code: str,
    to_person_code: str,
    show_minute: int,
    cue_reference: str = "",
    quick_change_seconds: int = 0,
) -> dict[str, Any]:
    """Plan a mid-show pack handoff, keeping the chain continuous.

    Handoffs run in show-minute order; the first giver is whoever
    wears the pack now, and each later giver is the previous
    receiver. A break in that chain is a pack nobody is holding.
    """
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if channel["kind"] != "wireless_mic":
            raise StateError(f"channel {channel['code']} is not wireless", code="not_wireless")
        if channel["status"] == "retired":
            raise StateError(f"channel {channel['code']} is retired", code="bad_transition")
        giver = people.get_person(conn, from_person_code)
        receiver = people.get_person(conn, to_person_code)
        for person in (giver, receiver):
            if person["status"] != "active":
                raise StateError(f"{person['code']} is inactive", code="person_inactive")
        if giver["id"] == receiver["id"]:
            raise ValidationError("a handoff needs two different people", code="same_person")
        show_minute = bounded_int(show_minute, "show_minute", minimum=0, maximum=10_000)
        quick_change_seconds = bounded_int(
            quick_change_seconds, "quick_change_seconds", minimum=0, maximum=3600
        )
        chain = rows_list(
            conn.execute(
                "SELECT * FROM sound_handoffs WHERE channel_id = ? AND status != 'cancelled'"
                " ORDER BY show_minute, id",
                (channel["id"],),
            ).fetchall()
        )
        if any(int(h["show_minute"]) == show_minute for h in chain):
            raise ConflictError(
                f"channel {channel['code']} already hands off at minute {show_minute}",
                code="handoff_clash",
            )
        before = [h for h in chain if int(h["show_minute"]) < show_minute]
        after = [h for h in chain if int(h["show_minute"]) > show_minute]
        expected_giver = int(before[-1]["to_person_id"]) if before else channel["person_id"]
        if expected_giver is None:
            raise StateError(
                f"channel {channel['code']} has no wearer to hand off from", code="no_wearer"
            )
        if int(giver["id"]) != int(expected_giver):
            raise ConflictError(
                "the handoff chain is broken: at that point the pack is with someone else",
                code="handoff_chain",
            )
        if after and int(after[0]["from_person_id"]) != int(receiver["id"]):
            raise ConflictError(
                "the handoff chain is broken: the next handoff starts with someone else",
                code="handoff_chain",
            )
        cursor = conn.execute(
            "INSERT INTO sound_handoffs (channel_id, from_person_id, to_person_id,"
            " show_minute, cue_reference, quick_change_seconds) VALUES (?, ?, ?, ?, ?, ?)",
            (
                channel["id"],
                giver["id"],
                receiver["id"],
                show_minute,
                clean_text(cue_reference, "cue_reference", max_length=60, allow_empty=True),
                quick_change_seconds,
            ),
        )
        handoff_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sound.handoff_add",
            "sound_handoff",
            handoff_id,
            {"channel": channel["code"], "show_minute": show_minute},
        )
    return _handoff_view(conn, handoff_id)


def set_handoff_status(
    conn: sqlite3.Connection, actor: str, handoff_id: int, *, status: str
) -> dict[str, Any]:
    """Complete or cancel a handoff, in chain order.

    Completing moves the channel's wearer; cancelling is only safe
    at the end of the chain, where nothing depends on it.
    """
    status = _choice(status, HANDOFF_STATUSES, "status")
    with mutate(conn):
        handoff = _handoff_view(conn, handoff_id)
        if handoff["status"] != "planned" or status == "planned":
            raise StateError(
                f"handoff #{handoff_id} is {handoff['status']}; it cannot become {status}",
                code="bad_transition",
            )
        chain = rows_list(
            conn.execute(
                "SELECT * FROM sound_handoffs WHERE channel_id = ? AND status != 'cancelled'"
                " ORDER BY show_minute, id",
                (handoff["channel_id"],),
            ).fetchall()
        )
        earlier_planned = [
            h
            for h in chain
            if int(h["show_minute"]) < int(handoff["show_minute"]) and h["status"] == "planned"
        ]
        later = [h for h in chain if int(h["show_minute"]) > int(handoff["show_minute"])]
        if status == "done" and earlier_planned:
            raise StateError(
                "an earlier handoff on this channel is still planned; complete them in order",
                code="handoff_order",
            )
        if status == "cancelled" and later:
            raise StateError(
                "later handoffs depend on this one; cancel from the end of the chain",
                code="handoff_chain",
            )
        conn.execute("UPDATE sound_handoffs SET status = ? WHERE id = ?", (status, handoff_id))
        if status == "done":
            conn.execute(
                "UPDATE sound_channels SET person_id = ? WHERE id = ?",
                (handoff["to_person_id"], handoff["channel_id"]),
            )
        audit.record(
            conn, actor, "sound.handoff_status", "sound_handoff", handoff_id, {"status": status}
        )
    return _handoff_view(conn, handoff_id)


def list_handoffs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List handoffs in show order."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(_choice(status, HANDOFF_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT h.id FROM sound_handoffs h
          JOIN sound_channels c ON c.id = h.channel_id {where}
         ORDER BY c.channel_number, h.show_minute, h.id
        """,
        params,
    ).fetchall()
    return [_handoff_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- faults


def _fault_view(conn: sqlite3.Connection, fault_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.*, c.code AS channel_code, pr.code AS production_code,
               pf.starts_at AS performance_starts_at
          FROM sound_faults f
          JOIN sound_channels c ON c.id = f.channel_id
          JOIN productions pr ON pr.id = c.production_id
          LEFT JOIN performances pf ON pf.id = f.performance_id
         WHERE f.id = ?
        """,
        (fault_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"sound fault #{fault_id} does not exist", code="fault_not_found")
    return view


def report_fault(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    channel_code: str,
    *,
    severity: str,
    description: str,
    reported_at: str,
    performance_id: int | None = None,
) -> dict[str, Any]:
    """Open a fault; high and critical faults fail the channel."""
    with mutate(conn):
        channel = get_channel(conn, production_code, channel_code)
        if channel["status"] == "retired":
            raise StateError(f"channel {channel['code']} is retired", code="bad_transition")
        severity = _choice(severity, FAULT_SEVERITIES, "severity")
        if performance_id is not None:
            performance = _performance(conn, performance_id)
            if int(performance["production_id"]) != int(channel["production_id"]):
                raise ValidationError(
                    "the performance belongs to a different production",
                    code="performance_mismatch",
                )
        moment = parse_datetime(reported_at, "reported_at")
        cursor = conn.execute(
            "INSERT INTO sound_faults (channel_id, performance_id, severity,"
            " description, reported_at) VALUES (?, ?, ?, ?, ?)",
            (
                channel["id"],
                performance_id,
                severity,
                clean_text(description, "description", max_length=1000),
                format_datetime(moment),
            ),
        )
        fault_id = int(cursor.lastrowid or 0)
        if severity in ("high", "critical") and channel["status"] in (
            "patched",
            "soundchecked",
            "live",
        ):
            conn.execute(
                "UPDATE sound_channels SET status = 'failed' WHERE id = ?", (channel["id"],)
            )
        audit.record(
            conn,
            actor,
            "sound.fault_report",
            "sound_fault",
            fault_id,
            {"channel": channel["code"], "severity": severity},
        )
    return _fault_view(conn, fault_id)


def resolve_fault(
    conn: sqlite3.Connection, actor: str, fault_id: int, *, resolved_at: str, resolution: str
) -> dict[str, Any]:
    """Resolve a fault in writing, unblocking the channel."""
    with mutate(conn):
        fault = _fault_view(conn, fault_id)
        if fault["resolved_at"] is not None:
            raise StateError(f"fault #{fault_id} is already resolved", code="bad_transition")
        moment = parse_datetime(resolved_at, "resolved_at")
        if format_datetime(moment) < str(fault["reported_at"]):
            raise ValidationError("resolution cannot predate the report", code="bad_time")
        conn.execute(
            "UPDATE sound_faults SET resolved_at = ?, resolution = ? WHERE id = ?",
            (
                format_datetime(moment),
                clean_text(resolution, "resolution", max_length=1000),
                fault_id,
            ),
        )
        audit.record(conn, actor, "sound.fault_resolve", "sound_fault", fault_id, {})
    return _fault_view(conn, fault_id)


def list_faults(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    open_only: bool = False,
) -> list[dict[str, Any]]:
    """List faults, open ones first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if open_only:
        clauses.append("f.resolved_at IS NULL")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT f.id FROM sound_faults f
          JOIN sound_channels c ON c.id = f.channel_id {where}
         ORDER BY f.resolved_at IS NOT NULL, f.reported_at, f.id
        """,
        params,
    ).fetchall()
    return [_fault_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def rf_plan(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """The coordinated RF plan: carriers, spacing and spare capacity."""
    production = productions.get_production(conn, production_code)
    channels = [
        c
        for c in list_channels(conn, production_code=production_code)
        if c["kind"] == "wireless_mic" and c["status"] != "retired"
    ]
    channels.sort(key=lambda c: int(c["frequency_khz"]))
    gaps = [int(b["frequency_khz"]) - int(a["frequency_khz"]) for a, b in pairwise(channels)]
    return {
        "production_code": production["code"],
        "title": production["title"],
        "min_spacing_khz": MIN_SPACING_KHZ,
        "carriers": channels,
        "carrier_count": len(channels),
        "tightest_gap_khz": min(gaps) if gaps else None,
        "span_khz": (
            int(channels[-1]["frequency_khz"]) - int(channels[0]["frequency_khz"])
            if len(channels) > 1
            else 0
        ),
        "weekly_hire_cents": sum(
            int(
                conn.execute(
                    "SELECT hire_cents_per_week FROM sound_packs WHERE id = ?", (c["pack_id"],)
                ).fetchone()["hire_cents_per_week"]
            )
            for c in channels
        ),
    }


def channel_plot(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """The full desk plot with counts by kind and status."""
    production = productions.get_production(conn, production_code)
    channels = list_channels(conn, production_code=production_code)
    by_kind: dict[str, int] = {}
    by_status: dict[str, int] = {}
    for channel in channels:
        by_kind[str(channel["kind"])] = by_kind.get(str(channel["kind"]), 0) + 1
        by_status[str(channel["status"])] = by_status.get(str(channel["status"]), 0) + 1
    return {
        "production_code": production["code"],
        "title": production["title"],
        "channels": channels,
        "by_kind": by_kind,
        "by_status": by_status,
        "open_faults": sum(int(c["open_faults"]) for c in channels),
        "planned_handoffs": sum(int(c["planned_handoffs"]) for c in channels),
    }


def readiness(
    conn: sqlite3.Connection, production_code: str, *, performance_id: int
) -> dict[str, Any]:
    """Can sound open this performance? Every blocker named.

    A channel counts when it is plotted for the show (not retired,
    not a spare): it must be patched, free of open faults, and --
    for wireless -- hold a passing check at this performance whose
    battery still clears the gate.
    """
    production = productions.get_production(conn, production_code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(production["id"]):
        raise ValidationError(
            "the performance belongs to a different production", code="performance_mismatch"
        )
    blockers: list[str] = []
    entries: list[dict[str, Any]] = []
    for channel in list_channels(conn, production_code=production_code):
        if channel["status"] == "retired" or channel["kind"] == "spare":
            continue
        latest = conn.execute(
            "SELECT * FROM sound_checks WHERE channel_id = ? AND performance_id = ?"
            " ORDER BY checked_at DESC, id DESC LIMIT 1",
            (channel["id"], performance_id),
        ).fetchone()
        check = row_dict(latest)
        problems: list[str] = []
        if channel["status"] == "planned":
            problems.append("not patched")
        if channel["status"] == "failed":
            problems.append("failed")
        if int(channel["open_faults"]) > 0:
            problems.append(f"{channel['open_faults']} open fault(s)")
        if check is None:
            problems.append("no soundcheck for this performance")
        elif check["result"] != "pass":
            problems.append("latest soundcheck failed")
        elif (
            channel["kind"] == "wireless_mic"
            and check["battery_percent"] is not None
            and int(check["battery_percent"]) < MIN_BATTERY_PERCENT
        ):
            problems.append(f"battery at {check['battery_percent']}%")
        entries.append(
            {
                "channel_code": channel["code"],
                "channel_number": channel["channel_number"],
                "kind": channel["kind"],
                "status": channel["status"],
                "person_code": channel["person_code"],
                "frequency_khz": channel["frequency_khz"],
                "latest_check": check,
                "problems": problems,
            }
        )
        blockers.extend(f"{channel['code']}: {problem}" for problem in problems)
    return {
        "production_code": production["code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "ready": not blockers,
        "blockers": blockers,
        "channels": entries,
    }
