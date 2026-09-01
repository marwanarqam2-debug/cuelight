"""Licensed spectrum: RF licences, coordinated channels, interference.

The ``sound`` module coordinates one production's channel plot. This
module manages the venue's **licensed spectrum estate** underneath it:
the **licences** that make transmission lawful at all (holder,
authority, band edges in kHz, validity window, a cap on simultaneous
channels), the **channels** coordinated inside each band, the physical
**devices** (bodypacks, handhelds, IEM and comms units, each with a
unique serial), and time-boxed **assignments** of a device on a channel
to a wearer in a production.

Coordination rules are enforced, not merely recorded:

* a channel's frequency must lie inside its licence band, and no two
  live (planned or active) channels on one licence sit closer than
  :data:`MIN_SPACING_KHZ`; retiring a channel frees its spectrum;
* an assignment is refused when the licence is suspended or revoked or
  does not cover the whole window, the channel is not active, the
  device is faulty or retired, the device, channel or wearer (within
  the production) is already committed at that time, another live
  carrier anywhere in the building sits inside the minimum spacing,
  or the licence's simultaneous-channel cap would be passed at the
  busiest overlapping moment;
* cancelling an assignment frees device, channel, wearer and cap;
  completing or marking a no-show closes it out.

**Interference incidents** are logged against a channel (and, when it
happened on a call, the assignment) and walk ``open -> investigating
-> resolved``; resolving demands a written resolution. Reports cover
licence expiries, a production's channel plan for a date with spacing
checks, per-licence utilisation against the simultaneous cap, and a
digest flagging expiring licences, unresolved incidents, faulty
devices and future assignments stranded on suspended licences.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, productions
from cuelight.db import mutate
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from cuelight.validation import (
    bounded_int,
    choice,
    clean_code,
    clean_text,
    format_datetime,
    parse_date,
    parse_datetime,
    require_actor,
)

LICENCE_STATUSES = ("active", "suspended", "revoked")
CHANNEL_STATUSES = ("planned", "active", "retired")
DEVICE_KINDS = ("bodypack", "handheld", "iem", "comms")
DEVICE_STATUSES = ("available", "in_service", "faulty", "retired")
ASSIGNMENT_STATUSES = ("scheduled", "completed", "no_show", "cancelled")
LIVE_ASSIGNMENT_STATUSES = ("scheduled", "completed")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "investigating", "resolved")
LICENCE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "active": ("suspended", "revoked"),
    "suspended": ("active", "revoked"),
    "revoked": (),
}
CHANNEL_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("active", "retired"),
    "active": ("retired",),
    "retired": (),
}
DEVICE_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "available": ("in_service", "faulty", "retired"),
    "in_service": ("available", "faulty", "retired"),
    "faulty": ("available", "retired"),
    "retired": (),
}
INCIDENT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "open": ("investigating",),
    "investigating": ("resolved",),
    "resolved": (),
}
# Minimum separation between coordinated carriers, in kHz. 400 kHz is
# the usual theatre coordination floor for UHF wireless microphones.
MIN_SPACING_KHZ = 400
MIN_FREQUENCY_KHZ = 1_000
MAX_FREQUENCY_KHZ = 6_000_000


def format_frequency(frequency_khz: int) -> str:
    """Render a kHz frequency as MHz with three decimals."""
    return f"{frequency_khz // 1000}.{frequency_khz % 1000:03d} MHz"


def spacing_capacity(band_low_khz: int, band_high_khz: int) -> int:
    """Carriers that fit a band at the minimum spacing, edges included."""
    return (band_high_khz - band_low_khz) // MIN_SPACING_KHZ + 1


def _peak_simultaneous(windows: list[tuple[datetime, datetime]]) -> int:
    """Busiest overlap count across half-open time windows."""
    events: list[tuple[datetime, int]] = []
    for starts, ends in windows:
        events.append((starts, 1))
        events.append((ends, -1))
    # Ends sort before starts at one instant: back-to-back is not overlap.
    events.sort(key=lambda event: (event[0], event[1]))
    peak = current = 0
    for _moment, delta in events:
        current += delta
        peak = max(peak, current)
    return peak


# ----------------------------------------------------------------- fetchers


def _licence_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM rf_licences WHERE code = ?",
        (clean_code(code, "licence code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"RF licence {code} not found", code="rf_licence_not_found")
    return dict(row)


def _channel_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, l.code AS licence_code, l.holder AS licence_holder,"
        " l.status AS licence_status, l.band_low_khz, l.band_high_khz,"
        " l.valid_from_on AS licence_valid_from_on,"
        " l.valid_to_on AS licence_valid_to_on,"
        " l.max_channels AS licence_max_channels"
        " FROM rf_channels c JOIN rf_licences l ON l.id = c.licence_id"
        " WHERE c.code = ?",
        (clean_code(code, "channel code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"RF channel {code} not found", code="rf_channel_not_found")
    return dict(row)


def _device_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM rf_devices WHERE code = ?",
        (clean_code(code, "device code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"RF device {code} not found", code="rf_device_not_found")
    return dict(row)


def _assignment_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, d.code AS device_code, d.kind AS device_kind,"
        " d.serial AS device_serial, d.status AS device_status,"
        " c.code AS channel_code, c.frequency_khz,"
        " c.status AS channel_status, l.code AS licence_code,"
        " l.status AS licence_status, p.code AS production_code"
        " FROM rf_assignments a"
        " JOIN rf_devices d ON d.id = a.device_id"
        " JOIN rf_channels c ON c.id = a.channel_id"
        " JOIN rf_licences l ON l.id = c.licence_id"
        " JOIN productions p ON p.id = a.production_id WHERE a.code = ?",
        (clean_code(code, "assignment code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"RF assignment {code} not found", code="rf_assignment_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, c.code AS channel_code, c.frequency_khz,"
        " l.code AS licence_code, a.code AS assignment_code"
        " FROM rf_incidents i"
        " JOIN rf_channels c ON c.id = i.channel_id"
        " JOIN rf_licences l ON l.id = c.licence_id"
        " LEFT JOIN rf_assignments a ON a.id = i.assignment_id"
        " WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"RF incident {code} not found", code="rf_incident_not_found")
    return dict(row)


def _live_assignments(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every scheduled/completed assignment with its channel frequency."""
    rows = conn.execute(
        "SELECT a.*, c.frequency_khz, c.licence_id"
        " FROM rf_assignments a JOIN rf_channels c ON c.id = a.channel_id"
        " WHERE a.status IN ('scheduled', 'completed')"
        " ORDER BY a.starts_at, a.code"
    ).fetchall()
    return [dict(row) for row in rows]


def _overlaps(item: dict[str, Any], starts: datetime, ends: datetime) -> bool:
    return str(item["starts_at"]) < format_datetime(ends) and format_datetime(starts) < str(
        item["ends_at"]
    )


# ----------------------------------------------------------------- licences


def add_licence(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    holder: str,
    authority: str,
    licence_number: str,
    band_low_khz: int,
    band_high_khz: int,
    valid_from_on: str,
    valid_to_on: str,
    max_channels: int,
    notes: str = "",
) -> dict[str, Any]:
    """Record a spectrum licence and the band it makes lawful."""
    actor = require_actor(actor)
    licence_code = clean_code(code, "licence code")
    bounded_int(band_low_khz, "band_low_khz", minimum=MIN_FREQUENCY_KHZ, maximum=MAX_FREQUENCY_KHZ)
    bounded_int(
        band_high_khz, "band_high_khz", minimum=MIN_FREQUENCY_KHZ, maximum=MAX_FREQUENCY_KHZ
    )
    if band_high_khz <= band_low_khz:
        raise ValidationError("band_high_khz must exceed band_low_khz", code="bad_band")
    bounded_int(max_channels, "max_channels", minimum=1, maximum=512)
    start = parse_date(valid_from_on, "valid_from_on")
    end = parse_date(valid_to_on, "valid_to_on")
    if end < start:
        raise ValidationError(
            "valid_to_on must not precede valid_from_on", code="bad_licence_dates"
        )
    clean_holder = clean_text(holder, "holder")
    clean_authority = clean_text(authority, "authority")
    clean_number = clean_text(licence_number, "licence_number", max_length=128)
    with mutate(conn):
        if conn.execute("SELECT id FROM rf_licences WHERE code = ?", (licence_code,)).fetchone():
            raise ConflictError(
                f"RF licence {licence_code} already exists", code="rf_licence_exists"
            )
        clash = conn.execute(
            "SELECT code FROM rf_licences WHERE authority = ? AND licence_number = ?",
            (clean_authority, clean_number),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{clean_authority} licence {clean_number} is already recorded"
                f" as {clash['code']}",
                code="rf_licence_number_exists",
            )
        cursor = conn.execute(
            "INSERT INTO rf_licences (code, holder, authority, licence_number,"
            " band_low_khz, band_high_khz, valid_from_on, valid_to_on,"
            " max_channels, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                licence_code,
                clean_holder,
                clean_authority,
                clean_number,
                band_low_khz,
                band_high_khz,
                start.isoformat(),
                end.isoformat(),
                max_channels,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "rf.licence_add",
            "rf_licence",
            int(cursor.lastrowid or 0),
            {"code": licence_code, "max_channels": max_channels},
        )
    return get_licence(conn, licence_code)


def get_licence(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One licence with band arithmetic and usage counts."""
    licence = _licence_record(conn, code)
    row = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM rf_channels WHERE licence_id = ?)"
        "   AS channels,"
        " (SELECT COUNT(*) FROM rf_channels"
        "   WHERE licence_id = ? AND status = 'active') AS active_channels,"
        " (SELECT COUNT(*) FROM rf_assignments a"
        "   JOIN rf_channels c ON c.id = a.channel_id"
        "   WHERE c.licence_id = ?"
        "     AND a.status IN ('scheduled', 'completed')) AS assignments,"
        " (SELECT COUNT(*) FROM rf_incidents i"
        "   JOIN rf_channels c ON c.id = i.channel_id"
        "   WHERE c.licence_id = ? AND i.status <> 'resolved')"
        "   AS open_incidents",
        (licence["id"], licence["id"], licence["id"], licence["id"]),
    ).fetchone()
    licence["channels"] = int(row["channels"])
    licence["active_channels"] = int(row["active_channels"])
    licence["assignments"] = int(row["assignments"])
    licence["open_incidents"] = int(row["open_incidents"])
    licence["band_width_khz"] = int(licence["band_high_khz"]) - int(licence["band_low_khz"])
    licence["band_low"] = format_frequency(int(licence["band_low_khz"]))
    licence["band_high"] = format_frequency(int(licence["band_high_khz"]))
    capacity = spacing_capacity(int(licence["band_low_khz"]), int(licence["band_high_khz"]))
    licence["spacing_capacity"] = capacity
    licence["effective_capacity"] = min(capacity, int(licence["max_channels"]))
    return licence


def list_licences(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Licences in expiry order, optionally filtered."""
    if status is not None:
        choice(status, LICENCE_STATUSES, "status")
    where = "WHERE status = ?" if status else ""
    params = [status] if status else []
    rows = conn.execute(
        f"SELECT code FROM rf_licences {where} ORDER BY valid_to_on, code", params
    ).fetchall()
    return [get_licence(conn, str(row["code"])) for row in rows]


def set_licence_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Suspend, reactivate or revoke a licence."""
    actor = require_actor(actor)
    choice(status, LICENCE_STATUSES, "status")
    with mutate(conn):
        licence = _licence_record(conn, code)
        if status not in LICENCE_TRANSITIONS[str(licence["status"])]:
            raise StateError(
                f"RF licence {licence['code']} is {licence['status']}"
                f" and cannot become {status}",
                code="bad_rf_licence_transition",
            )
        conn.execute("UPDATE rf_licences SET status = ? WHERE id = ?", (status, licence["id"]))
        audit.record(
            conn,
            actor,
            "rf.licence_status",
            "rf_licence",
            int(licence["id"]),
            {"code": licence["code"], "to": status},
        )
    return get_licence(conn, code)


# ----------------------------------------------------------------- channels


def add_channel(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    licence_code: str,
    frequency_khz: int,
    label: str = "",
) -> dict[str, Any]:
    """Coordinate one carrier inside a licence band, spacing enforced."""
    actor = require_actor(actor)
    channel_code = clean_code(code, "channel code")
    bounded_int(
        frequency_khz, "frequency_khz", minimum=MIN_FREQUENCY_KHZ, maximum=MAX_FREQUENCY_KHZ
    )
    with mutate(conn):
        licence = _licence_record(conn, licence_code)
        if licence["status"] == "revoked":
            raise StateError(
                f"RF licence {licence['code']} is revoked; no new channels",
                code="rf_licence_revoked",
            )
        if not int(licence["band_low_khz"]) <= frequency_khz <= int(licence["band_high_khz"]):
            raise ValidationError(
                f"{format_frequency(frequency_khz)} is outside licence"
                f" {licence['code']}'s band {format_frequency(int(licence['band_low_khz']))}"
                f" to {format_frequency(int(licence['band_high_khz']))}",
                code="frequency_outside_band",
            )
        if conn.execute("SELECT id FROM rf_channels WHERE code = ?", (channel_code,)).fetchone():
            raise ConflictError(
                f"RF channel {channel_code} already exists", code="rf_channel_exists"
            )
        neighbours = conn.execute(
            "SELECT code, frequency_khz FROM rf_channels"
            " WHERE licence_id = ? AND status <> 'retired'"
            " AND ABS(frequency_khz - ?) < ? ORDER BY frequency_khz",
            (licence["id"], frequency_khz, MIN_SPACING_KHZ),
        ).fetchall()
        if neighbours:
            near = neighbours[0]
            raise ConflictError(
                f"{format_frequency(frequency_khz)} is only"
                f" {abs(int(near['frequency_khz']) - frequency_khz)} kHz from"
                f" channel {near['code']} on licence {licence['code']};"
                f" coordinated carriers sit at least {MIN_SPACING_KHZ} kHz apart",
                code="frequency_spacing",
            )
        cursor = conn.execute(
            "INSERT INTO rf_channels (code, licence_id, frequency_khz, label)"
            " VALUES (?, ?, ?, ?)",
            (
                channel_code,
                licence["id"],
                frequency_khz,
                clean_text(label, "label", max_length=120, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "rf.channel_add",
            "rf_channel",
            int(cursor.lastrowid or 0),
            {"code": channel_code, "licence": licence["code"], "frequency_khz": frequency_khz},
        )
    return get_channel(conn, channel_code)


def get_channel(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One channel with assignment and incident counts."""
    channel = _channel_record(conn, code)
    row = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM rf_assignments"
        "   WHERE channel_id = ? AND status IN ('scheduled', 'completed'))"
        "   AS assignments,"
        " (SELECT COUNT(*) FROM rf_incidents"
        "   WHERE channel_id = ? AND status <> 'resolved') AS open_incidents",
        (channel["id"], channel["id"]),
    ).fetchone()
    channel["assignments"] = int(row["assignments"])
    channel["open_incidents"] = int(row["open_incidents"])
    channel["frequency"] = format_frequency(int(channel["frequency_khz"]))
    return channel


def list_channels(
    conn: sqlite3.Connection,
    *,
    licence_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Channels in frequency order, optionally filtered."""
    if status is not None:
        choice(status, CHANNEL_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if licence_code is not None:
        clauses.append("licence_id = ?")
        params.append(_licence_record(conn, licence_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM rf_channels {where} ORDER BY frequency_khz, code", params
    ).fetchall()
    return [get_channel(conn, str(row["code"])) for row in rows]


def set_channel_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Activate a planned channel or retire one, freeing its spectrum."""
    actor = require_actor(actor)
    choice(status, CHANNEL_STATUSES, "status")
    with mutate(conn):
        channel = _channel_record(conn, code)
        if status not in CHANNEL_TRANSITIONS[str(channel["status"])]:
            raise StateError(
                f"RF channel {channel['code']} is {channel['status']}"
                f" and cannot become {status}",
                code="bad_rf_channel_transition",
            )
        if status == "active" and channel["licence_status"] != "active":
            raise StateError(
                f"licence {channel['licence_code']} is {channel['licence_status']};"
                " its channels cannot go active",
                code="rf_licence_not_active",
            )
        if status == "retired":
            booked = conn.execute(
                "SELECT code FROM rf_assignments"
                " WHERE channel_id = ? AND status = 'scheduled'"
                " ORDER BY starts_at LIMIT 1",
                (channel["id"],),
            ).fetchone()
            if booked is not None:
                raise StateError(
                    f"channel {channel['code']} still carries scheduled"
                    f" assignment {booked['code']}; cancel it before retiring",
                    code="rf_channel_in_use",
                )
        conn.execute("UPDATE rf_channels SET status = ? WHERE id = ?", (status, channel["id"]))
        audit.record(
            conn,
            actor,
            "rf.channel_status",
            "rf_channel",
            int(channel["id"]),
            {"code": channel["code"], "to": status},
        )
    return get_channel(conn, code)


# ------------------------------------------------------------------ devices


def add_device(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    serial: str,
    battery_type: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register one transmitter/receiver unit by its unique serial."""
    actor = require_actor(actor)
    device_code = clean_code(code, "device code")
    choice(kind, DEVICE_KINDS, "kind")
    clean_serial = clean_text(serial, "serial", max_length=128)
    with mutate(conn):
        if conn.execute("SELECT id FROM rf_devices WHERE code = ?", (device_code,)).fetchone():
            raise ConflictError(f"RF device {device_code} already exists", code="rf_device_exists")
        clash = conn.execute(
            "SELECT code FROM rf_devices WHERE serial = ?", (clean_serial,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"serial {clean_serial} is already registered as {clash['code']}",
                code="rf_serial_exists",
            )
        cursor = conn.execute(
            "INSERT INTO rf_devices (code, kind, serial, battery_type, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                device_code,
                kind,
                clean_serial,
                clean_text(battery_type, "battery_type", max_length=60, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "rf.device_add",
            "rf_device",
            int(cursor.lastrowid or 0),
            {"code": device_code, "kind": kind},
        )
    return get_device(conn, device_code)


def get_device(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One device with its assignment load."""
    device = _device_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS assignments FROM rf_assignments"
        " WHERE device_id = ? AND status IN ('scheduled', 'completed')",
        (device["id"],),
    ).fetchone()
    device["assignments"] = int(row["assignments"])
    return device


def list_devices(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Devices by code, optionally filtered."""
    if kind is not None:
        choice(kind, DEVICE_KINDS, "kind")
    if status is not None:
        choice(status, DEVICE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM rf_devices {where} ORDER BY code", params).fetchall()
    return [get_device(conn, str(row["code"])) for row in rows]


def set_device_status(
    conn: sqlite3.Connection, actor: str, code: str, status: str
) -> dict[str, Any]:
    """Move a device through available/in-service/faulty/retired."""
    actor = require_actor(actor)
    choice(status, DEVICE_STATUSES, "status")
    with mutate(conn):
        device = _device_record(conn, code)
        if status not in DEVICE_TRANSITIONS[str(device["status"])]:
            raise StateError(
                f"RF device {device['code']} is {device['status']}" f" and cannot become {status}",
                code="bad_rf_device_transition",
            )
        if status == "retired":
            booked = conn.execute(
                "SELECT code FROM rf_assignments"
                " WHERE device_id = ? AND status = 'scheduled'"
                " ORDER BY starts_at LIMIT 1",
                (device["id"],),
            ).fetchone()
            if booked is not None:
                raise StateError(
                    f"device {device['code']} still carries scheduled"
                    f" assignment {booked['code']}; cancel it before retiring",
                    code="rf_device_in_use",
                )
        conn.execute("UPDATE rf_devices SET status = ? WHERE id = ?", (status, device["id"]))
        audit.record(
            conn,
            actor,
            "rf.device_status",
            "rf_device",
            int(device["id"]),
            {"code": device["code"], "to": status},
        )
    return get_device(conn, code)


# -------------------------------------------------------------- assignments


def _check_assignment_rules(
    conn: sqlite3.Connection,
    *,
    device: dict[str, Any],
    channel: dict[str, Any],
    production: dict[str, Any],
    wearer: str,
    starts: datetime,
    ends: datetime,
) -> None:
    """Every hard rule for a new assignment, refusals naming the rule."""
    if channel["licence_status"] != "active":
        raise StateError(
            f"licence {channel['licence_code']} is {channel['licence_status']}",
            code="rf_licence_not_active",
        )
    if not (
        str(channel["licence_valid_from_on"]) <= starts.date().isoformat()
        and ends.date().isoformat() <= str(channel["licence_valid_to_on"])
    ):
        raise StateError(
            f"licence {channel['licence_code']} covers"
            f" {channel['licence_valid_from_on']} to"
            f" {channel['licence_valid_to_on']}, not"
            f" {starts.date().isoformat()} to {ends.date().isoformat()}",
            code="outside_rf_licence_validity",
        )
    if channel["status"] != "active":
        raise StateError(
            f"channel {channel['code']} is {channel['status']}, not active",
            code="rf_channel_not_active",
        )
    if device["status"] in ("faulty", "retired"):
        raise StateError(
            f"device {device['code']} is {device['status']}",
            code="rf_device_unavailable",
        )
    overlapping = [item for item in _live_assignments(conn) if _overlaps(item, starts, ends)]
    for item in overlapping:
        if int(item["device_id"]) == int(device["id"]):
            raise ConflictError(
                f"device {device['code']} is already assigned on" f" {item['code']} at that time",
                code="rf_device_overlap",
            )
        if int(item["channel_id"]) == int(channel["id"]):
            raise ConflictError(
                f"channel {channel['code']} is already assigned on" f" {item['code']} at that time",
                code="rf_channel_overlap",
            )
        if (
            int(item["production_id"]) == int(production["id"])
            and str(item["wearer"]).lower() == wearer.lower()
        ):
            raise ConflictError(
                f"{wearer} already wears a device in {production['code']}"
                f" at that time ({item['code']})",
                code="rf_wearer_overlap",
            )
        gap = abs(int(item["frequency_khz"]) - int(channel["frequency_khz"]))
        if gap < MIN_SPACING_KHZ:
            raise ConflictError(
                f"{format_frequency(int(channel['frequency_khz']))} is only"
                f" {gap} kHz from the live carrier on assignment"
                f" {item['code']}; coordinated carriers sit at least"
                f" {MIN_SPACING_KHZ} kHz apart",
                code="rf_frequency_clash",
            )
    licence_windows = [
        (
            parse_datetime(str(item["starts_at"]), "starts_at"),
            parse_datetime(str(item["ends_at"]), "ends_at"),
        )
        for item in overlapping
        if int(item["licence_id"]) == int(channel["licence_id"])
    ]
    licence_windows.append((starts, ends))
    peak = _peak_simultaneous(licence_windows)
    if peak > int(channel["licence_max_channels"]):
        raise StateError(
            f"licence {channel['licence_code']} allows"
            f" {channel['licence_max_channels']} simultaneous channel(s);"
            f" this assignment would peak at {peak}",
            code="rf_licence_capacity",
        )


def add_assignment(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    device_code: str,
    channel_code: str,
    production_code: str,
    wearer: str,
    starts_at: str,
    ends_at: str,
    role_label: str = "",
) -> dict[str, Any]:
    """Assign a device on a channel to a wearer for one window."""
    actor = require_actor(actor)
    assignment_code = clean_code(code, "assignment code")
    clean_wearer = clean_text(wearer, "wearer", max_length=120)
    starts = parse_datetime(starts_at, "starts_at")
    ends = parse_datetime(ends_at, "ends_at")
    if ends <= starts:
        raise ValidationError("ends_at must be after starts_at", code="bad_assignment_times")
    if ends - starts > timedelta(days=7):
        raise ValidationError(
            "an RF assignment spans at most seven days; book each call",
            code="bad_assignment_times",
        )
    with mutate(conn):
        device = _device_record(conn, device_code)
        channel = _channel_record(conn, channel_code)
        production = productions.get_production(conn, production_code)
        if production["status"] == "cancelled":
            raise StateError(
                f"production {production['code']} is cancelled", code="production_cancelled"
            )
        if conn.execute(
            "SELECT id FROM rf_assignments WHERE code = ?", (assignment_code,)
        ).fetchone():
            raise ConflictError(
                f"RF assignment {assignment_code} already exists", code="rf_assignment_exists"
            )
        _check_assignment_rules(
            conn,
            device=device,
            channel=channel,
            production=production,
            wearer=clean_wearer,
            starts=starts,
            ends=ends,
        )
        cursor = conn.execute(
            "INSERT INTO rf_assignments (code, device_id, channel_id,"
            " production_id, wearer, role_label, starts_at, ends_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                assignment_code,
                device["id"],
                channel["id"],
                production["id"],
                clean_wearer,
                clean_text(role_label, "role_label", max_length=120, allow_empty=True),
                format_datetime(starts),
                format_datetime(ends),
            ),
        )
        audit.record(
            conn,
            actor,
            "rf.assignment_add",
            "rf_assignment",
            int(cursor.lastrowid or 0),
            {
                "code": assignment_code,
                "device": device["code"],
                "channel": channel["code"],
                "wearer": clean_wearer,
            },
        )
    return get_assignment(conn, assignment_code)


def get_assignment(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One assignment with frequency and duration resolved."""
    assignment = _assignment_record(conn, code)
    assignment["frequency"] = format_frequency(int(assignment["frequency_khz"]))
    starts = parse_datetime(str(assignment["starts_at"]), "starts_at")
    ends = parse_datetime(str(assignment["ends_at"]), "ends_at")
    assignment["minutes"] = int((ends - starts).total_seconds()) // 60
    row = conn.execute(
        "SELECT COUNT(*) AS incidents FROM rf_incidents WHERE assignment_id = ?",
        (assignment["id"],),
    ).fetchone()
    assignment["incidents"] = int(row["incidents"])
    return assignment


def list_assignments(
    conn: sqlite3.Connection,
    *,
    device_code: str | None = None,
    channel_code: str | None = None,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Assignments in call order, optionally filtered."""
    if status is not None:
        choice(status, ASSIGNMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if device_code is not None:
        clauses.append("device_id = ?")
        params.append(_device_record(conn, device_code)["id"])
    if channel_code is not None:
        clauses.append("channel_id = ?")
        params.append(_channel_record(conn, channel_code)["id"])
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM rf_assignments {where} ORDER BY starts_at, code", params
    ).fetchall()
    return [get_assignment(conn, str(row["code"])) for row in rows]


def cancel_assignment(
    conn: sqlite3.Connection, actor: str, code: str, *, reason: str = ""
) -> dict[str, Any]:
    """Cancel a scheduled assignment, freeing device, channel and cap."""
    actor = require_actor(actor)
    clean_reason = clean_text(reason, "reason", max_length=500, allow_empty=True)
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled":
            raise StateError(
                f"RF assignment {assignment['code']} is {assignment['status']}"
                " and cannot be cancelled",
                code="bad_rf_assignment_transition",
            )
        conn.execute(
            "UPDATE rf_assignments SET status = 'cancelled'," " cancel_reason = ? WHERE id = ?",
            (clean_reason, assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            "rf.assignment_cancel",
            "rf_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "reason": clean_reason},
        )
    return get_assignment(conn, code)


def _close_assignment(
    conn: sqlite3.Connection, actor: str, code: str, *, at: str, status: str
) -> dict[str, Any]:
    """Complete or no-show a scheduled assignment at a stated moment."""
    actor = require_actor(actor)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        assignment = _assignment_record(conn, code)
        if assignment["status"] != "scheduled":
            raise StateError(
                f"RF assignment {assignment['code']} is {assignment['status']}"
                f" and cannot become {status}",
                code="bad_rf_assignment_transition",
            )
        starts = parse_datetime(str(assignment["starts_at"]), "starts_at")
        ends = parse_datetime(str(assignment["ends_at"]), "ends_at")
        if status == "completed" and moment < starts:
            raise ValidationError(
                "an assignment completes once its window has started",
                code="bad_close_time",
            )
        if status == "no_show" and moment < ends:
            raise ValidationError(
                "a no-show is marked once the window has ended", code="bad_close_time"
            )
        conn.execute(
            "UPDATE rf_assignments SET status = ?, closed_at = ? WHERE id = ?",
            (status, format_datetime(moment), assignment["id"]),
        )
        audit.record(
            conn,
            actor,
            f"rf.assignment_{status}",
            "rf_assignment",
            int(assignment["id"]),
            {"code": assignment["code"], "at": format_datetime(moment)},
        )
    return get_assignment(conn, code)


def complete_assignment(
    conn: sqlite3.Connection, actor: str, code: str, *, at: str
) -> dict[str, Any]:
    """Close out an assignment that ran."""
    return _close_assignment(conn, actor, code, at=at, status="completed")


def mark_no_show(conn: sqlite3.Connection, actor: str, code: str, *, at: str) -> dict[str, Any]:
    """Close out an assignment whose wearer never collected the device."""
    return _close_assignment(conn, actor, code, at=at, status="no_show")


# ---------------------------------------------------------------- incidents


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    channel_code: str,
    severity: str,
    description: str,
    reported_at: str,
    assignment_code: str | None = None,
) -> dict[str, Any]:
    """Log an interference incident against a channel, open for triage."""
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, INCIDENT_SEVERITIES, "severity")
    reported = parse_datetime(reported_at, "reported_at")
    with mutate(conn):
        channel = _channel_record(conn, channel_code)
        assignment_id: int | None = None
        if assignment_code is not None:
            assignment = _assignment_record(conn, assignment_code)
            if int(assignment["channel_id"]) != int(channel["id"]):
                raise ConflictError(
                    f"assignment {assignment['code']} runs on channel"
                    f" {assignment['channel_code']}, not {channel['code']}",
                    code="rf_incident_channel_mismatch",
                )
            assignment_id = int(assignment["id"])
        if conn.execute("SELECT id FROM rf_incidents WHERE code = ?", (incident_code,)).fetchone():
            raise ConflictError(
                f"RF incident {incident_code} already exists", code="rf_incident_exists"
            )
        cursor = conn.execute(
            "INSERT INTO rf_incidents (code, channel_id, assignment_id,"
            " severity, description, reported_at) VALUES (?, ?, ?, ?, ?, ?)",
            (
                incident_code,
                channel["id"],
                assignment_id,
                severity,
                clean_text(description, "description", max_length=1000),
                format_datetime(reported),
            ),
        )
        audit.record(
            conn,
            actor,
            "rf.incident_add",
            "rf_incident",
            int(cursor.lastrowid or 0),
            {"code": incident_code, "channel": channel["code"], "severity": severity},
        )
    return get_incident(conn, incident_code)


def get_incident(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One interference incident with channel and assignment resolved."""
    incident = _incident_record(conn, code)
    incident["frequency"] = format_frequency(int(incident["frequency_khz"]))
    return incident


def list_incidents(
    conn: sqlite3.Connection,
    *,
    channel_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """Incidents in report order, optionally filtered."""
    if status is not None:
        choice(status, INCIDENT_STATUSES, "status")
    if severity is not None:
        choice(severity, INCIDENT_SEVERITIES, "severity")
    clauses: list[str] = []
    params: list[Any] = []
    if channel_code is not None:
        clauses.append("channel_id = ?")
        params.append(_channel_record(conn, channel_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM rf_incidents {where} ORDER BY reported_at, code", params
    ).fetchall()
    return [get_incident(conn, str(row["code"])) for row in rows]


def investigate_incident(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open incident into investigation."""
    actor = require_actor(actor)
    with mutate(conn):
        incident = _incident_record(conn, code)
        if "investigating" not in INCIDENT_TRANSITIONS[str(incident["status"])]:
            raise StateError(
                f"RF incident {incident['code']} is {incident['status']}"
                " and cannot be investigated",
                code="bad_rf_incident_transition",
            )
        conn.execute(
            "UPDATE rf_incidents SET status = 'investigating' WHERE id = ?",
            (incident["id"],),
        )
        audit.record(
            conn,
            actor,
            "rf.incident_investigate",
            "rf_incident",
            int(incident["id"]),
            {"code": incident["code"]},
        )
    return get_incident(conn, code)


def resolve_incident(
    conn: sqlite3.Connection, actor: str, code: str, *, resolution: str, at: str
) -> dict[str, Any]:
    """Resolve an investigated incident, with the fix in writing."""
    actor = require_actor(actor)
    clean_resolution = clean_text(resolution, "resolution", max_length=1000)
    moment = parse_datetime(at, "at")
    with mutate(conn):
        incident = _incident_record(conn, code)
        if "resolved" not in INCIDENT_TRANSITIONS[str(incident["status"])]:
            raise StateError(
                f"RF incident {incident['code']} is {incident['status']}"
                " and cannot be resolved from there",
                code="bad_rf_incident_transition",
            )
        if moment < parse_datetime(str(incident["reported_at"]), "reported_at"):
            raise ValidationError(
                "an incident resolves no earlier than it was reported",
                code="bad_resolution_time",
            )
        conn.execute(
            "UPDATE rf_incidents SET status = 'resolved', resolution = ?,"
            " resolved_at = ? WHERE id = ?",
            (clean_resolution, format_datetime(moment), incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "rf.incident_resolve",
            "rf_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolution": clean_resolution},
        )
    return get_incident(conn, code)


# ------------------------------------------------------------------ reports


def expiry_report(conn: sqlite3.Connection, *, as_of: str, within_days: int = 30) -> dict[str, Any]:
    """Live licences expiring (or already expired) inside a window."""
    on = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    horizon = on + timedelta(days=within_days)
    expiring = []
    for licence in list_licences(conn):
        if licence["status"] == "revoked":
            continue
        expires = parse_date(str(licence["valid_to_on"]), "valid_to_on")
        if expires <= horizon:
            item = dict(licence)
            item["days_left"] = (expires - on).days
            item["expired"] = expires < on
            expiring.append(item)
    return {
        "as_of": on.isoformat(),
        "within_days": within_days,
        "licences": expiring,
        "licence_count": len(expiring),
        "expired_count": sum(1 for item in expiring if item["expired"]),
    }


def channel_plan(conn: sqlite3.Connection, *, production_code: str, on: str) -> dict[str, Any]:
    """One production's carriers for a date, spacing checked in order."""
    day = parse_date(on, "on")
    production = productions.get_production(conn, production_code)
    rows = [
        item
        for item in list_assignments(conn, production_code=production_code)
        if item["status"] in LIVE_ASSIGNMENT_STATUSES
        and str(item["starts_at"])[:10] <= day.isoformat() <= str(item["ends_at"])[:10]
    ]
    rows.sort(key=lambda item: (int(item["frequency_khz"]), str(item["starts_at"])))
    plan = []
    clashes = 0
    for index, item in enumerate(rows):
        entry = dict(item)
        if index + 1 < len(rows):
            gap = int(rows[index + 1]["frequency_khz"]) - int(item["frequency_khz"])
            entry["spacing_to_next_khz"] = gap
            entry["spacing_ok"] = gap >= MIN_SPACING_KHZ
            if gap < MIN_SPACING_KHZ:
                clashes += 1
        else:
            entry["spacing_to_next_khz"] = None
            entry["spacing_ok"] = True
        plan.append(entry)
    return {
        "production_code": production["code"],
        "on": day.isoformat(),
        "assignments": plan,
        "assignment_count": len(plan),
        "distinct_channels": len({int(item["channel_id"]) for item in plan}),
        "spacing_clashes": clashes,
        "min_spacing_khz": MIN_SPACING_KHZ,
    }


def utilisation_report(conn: sqlite3.Connection, *, from_on: str, to_on: str) -> dict[str, Any]:
    """Per-licence load over a window against the simultaneous cap."""
    start = parse_date(from_on, "from_on")
    end = parse_date(to_on, "to_on")
    if end < start:
        raise ValidationError("to_on must not precede from_on", code="bad_report_dates")
    window_start = datetime(start.year, start.month, start.day)
    window_end = datetime(end.year, end.month, end.day) + timedelta(days=1)
    live = [item for item in _live_assignments(conn) if _overlaps(item, window_start, window_end)]
    licences = []
    for licence in list_licences(conn):
        mine = [item for item in live if int(item["licence_id"]) == int(licence["id"])]
        windows = [
            (
                max(parse_datetime(str(item["starts_at"]), "starts_at"), window_start),
                min(parse_datetime(str(item["ends_at"]), "ends_at"), window_end),
            )
            for item in mine
        ]
        peak = _peak_simultaneous(windows)
        cap = int(licence["max_channels"])
        licences.append(
            {
                "licence_code": licence["code"],
                "holder": licence["holder"],
                "status": licence["status"],
                "channels": int(licence["channels"]),
                "active_channels": int(licence["active_channels"]),
                "assignments": len(mine),
                "assignment_minutes": sum(
                    int((ends - starts).total_seconds()) // 60 for starts, ends in windows
                ),
                "peak_simultaneous": peak,
                "max_channels": cap,
                "peak_bp_of_cap": peak * 10_000 // cap if cap else 0,
                "at_capacity": peak >= cap,
                "open_incidents": int(licence["open_incidents"]),
            }
        )
    licences.sort(key=lambda item: (-int(item["peak_bp_of_cap"]), str(item["licence_code"])))
    return {
        "from_on": start.isoformat(),
        "to_on": end.isoformat(),
        "licences": licences,
        "licence_count": len(licences),
        "assignments": sum(int(item["assignments"]) for item in licences),
        "at_capacity": sum(1 for item in licences if item["at_capacity"]),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """One-screen licensed-spectrum position needing attention."""
    on = parse_date(as_of, "as_of")
    expiries = expiry_report(conn, as_of=as_of, within_days=30)
    incidents = [item for item in list_incidents(conn) if item["status"] != "resolved"]
    faulty = list_devices(conn, status="faulty")
    stranded = [
        item
        for item in list_assignments(conn, status="scheduled")
        if item["licence_status"] != "active" and str(item["starts_at"])[:10] >= on.isoformat()
    ]
    today = [
        item
        for item in list_assignments(conn)
        if item["status"] in LIVE_ASSIGNMENT_STATUSES
        and str(item["starts_at"])[:10] <= on.isoformat() <= str(item["ends_at"])[:10]
    ]
    attention = int(expiries["licence_count"]) + len(incidents) + len(faulty) + len(stranded)
    return {
        "as_of": on.isoformat(),
        "active_licences": len(list_licences(conn, status="active")),
        "active_channels": len(list_channels(conn, status="active")),
        "devices": len(list_devices(conn)),
        "expiring_licences": int(expiries["licence_count"]),
        "expired_licences": int(expiries["expired_count"]),
        "open_incidents": len(incidents),
        "critical_incidents": sum(1 for item in incidents if item["severity"] == "critical"),
        "faulty_devices": len(faulty),
        "stranded_assignments": len(stranded),
        "assignments_today": len(today),
        "attention_count": attention,
    }
