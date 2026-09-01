"""Projection and video: surfaces, media assets, playback, cues.

A production's video design sits on **surfaces** -- cyclorama,
gauze, screen, scenic flat, floor, LED wall -- fixed to a stage,
fed by **playback servers** whose physical outputs are finite.
An **output** marries one surface to one server output for one
production: a server output serves one live mapping at a time, a
surface takes one feed per production, and the projector must be
bright enough for the surface area or the mapping is refused.

**Media assets** are versioned and checksummed. Revising an asset
supersedes the old version rather than overwriting it, approval is
a named sign-off inside the asset's rights window, and a cue may
only play an approved asset whose rights cover the performance
date and whose picture actually fits the surface (aspect within
tolerance, enough pixels across).

**Content cues** land on an output at a show second, on a layer,
for a duration plus fade. Two cues on one layer of one output may
not overlap, and no output carries more than four layers at once.
Outputs earn ``aligned`` through a **calibration** record whose
brightness, focus and alignment scores clear their gates; a failed
calibration or a serious **fault** knocks the output to ``failed``
and open faults keep it off the air. Every cue execution at a
performance is logged, and a failed execution opens a fault.
Reports cover the production video plan, server load and a
per-performance readiness verdict naming every blocker.
"""

from __future__ import annotations

import re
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

SURFACE_KINDS = ("cyclorama", "gauze", "screen", "scenic_flat", "floor", "ceiling", "led_wall")
SURFACE_STATUSES = ("active", "maintenance", "retired")
SERVER_STATUSES = ("active", "maintenance", "retired")
ASSET_KINDS = ("still", "video", "animation", "live_feed", "text", "test_pattern")
ASSET_STATUSES = ("draft", "approved", "superseded", "withdrawn")
OUTPUT_STATUSES = ("planned", "aligned", "live", "failed", "retired")
OUTPUT_TRANSITIONS: dict[str, tuple[str, ...]] = {
    "planned": ("failed", "retired"),
    "aligned": ("live", "failed", "retired"),
    "live": ("failed", "retired"),
    "failed": ("planned", "retired"),
    "retired": (),
}
CUE_STATUSES = ("planned", "locked", "cancelled")
CALIBRATION_RESULTS = ("pass", "fail")
FAULT_SEVERITIES = ("low", "medium", "high", "critical")
EXECUTION_OUTCOMES = ("executed", "skipped", "failed")
# Projector brightness demanded per square metre of surface.
LUMENS_PER_M2 = 300
# Simultaneous layers one output may composite.
MAX_LAYERS = 4
# Calibration scores (percent) a pass must clear.
MIN_CALIBRATION_SCORE = 80
_CHECKSUM_RE = re.compile(r"^[0-9a-f]{32,128}$")


def _day(value: str, field: str) -> str:
    return parse_date(value, field).isoformat()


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


def required_lumens(width_cm: int, height_cm: int) -> int:
    """Brightness a projector needs for a surface of this size."""
    area_m2_x100 = width_cm * height_cm // 100
    return (area_m2_x100 * LUMENS_PER_M2 + 99) // 100


# ------------------------------------------------------------------ surfaces


def _surface_view(conn: sqlite3.Connection, surface_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, st.code AS stage_code, v.code AS venue_code,
               (SELECT COUNT(*) FROM projection_outputs o
                 WHERE o.surface_id = s.id AND o.status != 'retired') AS live_outputs
          FROM projection_surfaces s
          JOIN stages st ON st.id = s.stage_id
          JOIN venues v ON v.id = st.venue_id
         WHERE s.id = ?
        """,
        (surface_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"projection surface #{surface_id} does not exist", code="surface_not_found"
        )
    view["required_lumens"] = required_lumens(int(view["width_cm"]), int(view["height_cm"]))
    return view


def get_surface(
    conn: sqlite3.Connection, venue_code: str, stage_code: str, surface_code: str
) -> dict[str, Any]:
    """Fetch one surface by venue + stage + code."""
    stage = venues.get_stage(conn, venue_code, stage_code)
    row = conn.execute(
        "SELECT id FROM projection_surfaces WHERE stage_id = ? AND code = ?",
        (stage["id"], clean_code(surface_code, "surface code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"surface {surface_code} does not exist on {stage['venue_code']}/{stage['code']}",
            code="surface_not_found",
        )
    return _surface_view(conn, int(row["id"]))


def add_surface(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    stage_code: str,
    code: str,
    name: str,
    kind: str,
    width_cm: int,
    height_cm: int,
) -> dict[str, Any]:
    """Register a projection surface on a stage."""
    with mutate(conn):
        stage = venues.get_stage(conn, venue_code, stage_code)
        if stage["status"] == "retired":
            raise StateError(f"stage {stage['code']} is retired", code="stage_retired")
        code = clean_code(code, "surface code")
        kind = _choice(kind, SURFACE_KINDS, "kind")
        width_cm = bounded_int(width_cm, "width_cm", minimum=10, maximum=10_000)
        height_cm = bounded_int(height_cm, "height_cm", minimum=10, maximum=10_000)
        if conn.execute(
            "SELECT 1 FROM projection_surfaces WHERE stage_id = ? AND code = ?", (stage["id"], code)
        ).fetchone():
            raise ConflictError(
                f"surface {code} already exists on {stage['code']}", code="duplicate_surface"
            )
        cursor = conn.execute(
            "INSERT INTO projection_surfaces (stage_id, code, name, kind, width_cm, height_cm)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (stage["id"], code, clean_text(name, "name"), kind, width_cm, height_cm),
        )
        surface_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "projection.surface_add", "projection_surface", surface_id, {"code": code}
        )
    return _surface_view(conn, surface_id)


def set_surface_status(
    conn: sqlite3.Connection,
    actor: str,
    venue_code: str,
    stage_code: str,
    surface_code: str,
    *,
    status: str,
) -> dict[str, Any]:
    """Maintain or retire a surface; fed surfaces stay put."""
    status = _choice(status, SURFACE_STATUSES, "status")
    with mutate(conn):
        surface = get_surface(conn, venue_code, stage_code, surface_code)
        if surface["status"] == status:
            raise StateError(
                f"surface {surface['code']} is already {status}", code="bad_transition"
            )
        if surface["status"] == "retired":
            raise StateError(f"surface {surface['code']} is retired", code="bad_transition")
        if status != "active" and int(surface["live_outputs"]) > 0:
            raise StateError(
                f"surface {surface['code']} still has {surface['live_outputs']} live output(s)",
                code="surface_in_use",
            )
        conn.execute(
            "UPDATE projection_surfaces SET status = ? WHERE id = ?", (status, surface["id"])
        )
        audit.record(
            conn,
            actor,
            "projection.surface_status",
            "projection_surface",
            int(surface["id"]),
            {"status": status},
        )
    return _surface_view(conn, int(surface["id"]))


def list_surfaces(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List projection surfaces."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("v.id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("s.status = ?")
        params.append(_choice(status, SURFACE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT s.id FROM projection_surfaces s
          JOIN stages st ON st.id = s.stage_id
          JOIN venues v ON v.id = st.venue_id {where}
         ORDER BY v.code, st.code, s.code
        """,
        params,
    ).fetchall()
    return [_surface_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- servers


def _server_view(conn: sqlite3.Connection, server_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT s.*, v.code AS venue_code,
               (SELECT COUNT(*) FROM projection_outputs o
                 WHERE o.server_id = s.id AND o.status != 'retired') AS outputs_used
          FROM projection_servers s
          JOIN venues v ON v.id = s.venue_id
         WHERE s.id = ?
        """,
        (server_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"projection server #{server_id} does not exist", code="server_not_found"
        )
    view["outputs_free"] = int(view["output_capacity"]) - int(view["outputs_used"])
    return view


def get_server(conn: sqlite3.Connection, venue_code: str, server_code: str) -> dict[str, Any]:
    """Fetch one playback server by venue + code."""
    venue = venues.get_venue(conn, venue_code)
    row = conn.execute(
        "SELECT id FROM projection_servers WHERE venue_id = ? AND code = ?",
        (venue["id"], clean_code(server_code, "server code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"server {server_code} does not exist at {venue['code']}", code="server_not_found"
        )
    return _server_view(conn, int(row["id"]))


def add_server(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    name: str,
    output_capacity: int,
    hire_cents_per_week: int = 0,
) -> dict[str, Any]:
    """Register a playback server with its physical output count."""
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        code = clean_code(code, "server code")
        output_capacity = bounded_int(output_capacity, "output_capacity", minimum=1, maximum=64)
        hire_cents_per_week = bounded_int(
            hire_cents_per_week, "hire_cents_per_week", minimum=0, maximum=10_000_000
        )
        if conn.execute(
            "SELECT 1 FROM projection_servers WHERE venue_id = ? AND code = ?", (venue["id"], code)
        ).fetchone():
            raise ConflictError(
                f"server {code} already exists at {venue['code']}", code="duplicate_server"
            )
        cursor = conn.execute(
            "INSERT INTO projection_servers (venue_id, code, name, output_capacity,"
            " hire_cents_per_week) VALUES (?, ?, ?, ?, ?)",
            (venue["id"], code, clean_text(name, "name"), output_capacity, hire_cents_per_week),
        )
        server_id = int(cursor.lastrowid or 0)
        audit.record(
            conn, actor, "projection.server_add", "projection_server", server_id, {"code": code}
        )
    return _server_view(conn, server_id)


def set_server_status(
    conn: sqlite3.Connection, actor: str, venue_code: str, server_code: str, *, status: str
) -> dict[str, Any]:
    """Maintain or retire a server; servers feeding outputs stay put."""
    status = _choice(status, SERVER_STATUSES, "status")
    with mutate(conn):
        server = get_server(conn, venue_code, server_code)
        if server["status"] == status:
            raise StateError(f"server {server['code']} is already {status}", code="bad_transition")
        if server["status"] == "retired":
            raise StateError(f"server {server['code']} is retired", code="bad_transition")
        if status != "active" and int(server["outputs_used"]) > 0:
            raise StateError(
                f"server {server['code']} still feeds {server['outputs_used']} output(s)",
                code="server_in_use",
            )
        conn.execute(
            "UPDATE projection_servers SET status = ? WHERE id = ?", (status, server["id"])
        )
        audit.record(
            conn,
            actor,
            "projection.server_status",
            "projection_server",
            int(server["id"]),
            {"status": status},
        )
    return _server_view(conn, int(server["id"]))


def list_servers(
    conn: sqlite3.Connection, *, venue_code: str | None = None
) -> list[dict[str, Any]]:
    """List playback servers with output load."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("s.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT s.id FROM projection_servers s {where} ORDER BY s.code", params
    ).fetchall()
    return [_server_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- assets


def _asset_view(conn: sqlite3.Connection, asset_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT a.*, pr.code AS production_code, ap.code AS approver_code,
               (SELECT COUNT(*) FROM projection_cues c
                 WHERE c.asset_id = a.id AND c.status != 'cancelled') AS cues
          FROM projection_assets a
          JOIN productions pr ON pr.id = a.production_id
          LEFT JOIN people ap ON ap.id = a.approver_person_id
         WHERE a.id = ?
        """,
        (asset_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"projection asset #{asset_id} does not exist", code="asset_not_found")
    return view


def get_asset(
    conn: sqlite3.Connection, production_code: str, asset_code: str, *, version: int | None = None
) -> dict[str, Any]:
    """Fetch an asset: a named version, or the newest one."""
    production = productions.get_production(conn, production_code)
    code = clean_code(asset_code, "asset code")
    if version is not None:
        row = conn.execute(
            "SELECT id FROM projection_assets WHERE production_id = ? AND code = ? AND version = ?",
            (production["id"], code, version),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT id FROM projection_assets WHERE production_id = ? AND code = ?"
            " ORDER BY version DESC LIMIT 1",
            (production["id"], code),
        ).fetchone()
    if row is None:
        raise NotFoundError(
            f"asset {asset_code} does not exist on {production['code']}", code="asset_not_found"
        )
    return _asset_view(conn, int(row["id"]))


def _clean_checksum(value: str) -> str:
    checksum = value.strip().lower()
    if not _CHECKSUM_RE.match(checksum):
        raise ValidationError("checksum must be 32-128 hex characters", code="bad_checksum")
    return checksum


def _insert_asset(
    conn: sqlite3.Connection,
    production: dict[str, Any],
    *,
    code: str,
    title: str,
    kind: str,
    version: int,
    checksum: str,
    width_px: int,
    height_px: int,
    duration_seconds: int,
    rights_from: str,
    rights_until: str,
    licence_cents: int,
) -> int:
    kind = _choice(kind, ASSET_KINDS, "kind")
    width_px = bounded_int(width_px, "width_px", minimum=16, maximum=32_768)
    height_px = bounded_int(height_px, "height_px", minimum=16, maximum=32_768)
    duration_seconds = bounded_int(duration_seconds, "duration_seconds", minimum=0, maximum=86_400)
    if kind in ("video", "animation") and duration_seconds == 0:
        raise ValidationError(f"a {kind} asset needs a duration", code="duration_required")
    rights_from, rights_until = _day(rights_from, "rights_from"), _day(rights_until, "rights_until")
    if rights_until < rights_from:
        raise ValidationError("rights_until must not precede rights_from", code="bad_date_range")
    licence_cents = bounded_int(licence_cents, "licence_cents", minimum=0, maximum=100_000_000)
    cursor = conn.execute(
        "INSERT INTO projection_assets (production_id, code, title, kind, version, checksum,"
        " width_px, height_px, duration_seconds, rights_from, rights_until, licence_cents)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            production["id"],
            code,
            clean_text(title, "title"),
            kind,
            version,
            _clean_checksum(checksum),
            width_px,
            height_px,
            duration_seconds,
            rights_from,
            rights_until,
            licence_cents,
        ),
    )
    return int(cursor.lastrowid or 0)


def add_asset(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    title: str,
    kind: str,
    checksum: str,
    width_px: int,
    height_px: int,
    duration_seconds: int = 0,
    rights_from: str,
    rights_until: str,
    licence_cents: int = 0,
) -> dict[str, Any]:
    """Register version 1 of a media asset (draft until approved)."""
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "asset code")
        if conn.execute(
            "SELECT 1 FROM projection_assets WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"asset {code} already exists on {production['code']}; revise it instead",
                code="duplicate_asset",
            )
        asset_id = _insert_asset(
            conn,
            production,
            code=code,
            title=title,
            kind=kind,
            version=1,
            checksum=checksum,
            width_px=width_px,
            height_px=height_px,
            duration_seconds=duration_seconds,
            rights_from=rights_from,
            rights_until=rights_until,
            licence_cents=licence_cents,
        )
        audit.record(
            conn,
            actor,
            "projection.asset_add",
            "projection_asset",
            asset_id,
            {"code": code, "version": 1},
        )
    return _asset_view(conn, asset_id)


def revise_asset(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    asset_code: str,
    *,
    checksum: str,
    width_px: int,
    height_px: int,
    duration_seconds: int = 0,
    rights_from: str,
    rights_until: str,
    licence_cents: int = 0,
    title: str | None = None,
) -> dict[str, Any]:
    """Cut a new version; the old one is superseded, never overwritten.

    The checksum must actually change -- a revision that is bit-for-
    bit the old file is a paperwork exercise, not a revision. Cues
    keep pointing at the version they were plotted against, so a
    superseded asset with live cues is named in the plan report.
    """
    with mutate(conn):
        current = get_asset(conn, production_code, asset_code)
        if current["status"] == "withdrawn":
            raise StateError(f"asset {current['code']} is withdrawn", code="asset_withdrawn")
        if _clean_checksum(checksum) == current["checksum"]:
            raise ValidationError(
                "the new version's checksum matches the current one", code="checksum_unchanged"
            )
        production = productions.get_production(conn, production_code)
        conn.execute(
            "UPDATE projection_assets SET status = 'superseded' WHERE id = ?", (current["id"],)
        )
        asset_id = _insert_asset(
            conn,
            production,
            code=str(current["code"]),
            title=title if title is not None else str(current["title"]),
            kind=str(current["kind"]),
            version=int(current["version"]) + 1,
            checksum=checksum,
            width_px=width_px,
            height_px=height_px,
            duration_seconds=duration_seconds,
            rights_from=rights_from,
            rights_until=rights_until,
            licence_cents=licence_cents,
        )
        audit.record(
            conn,
            actor,
            "projection.asset_revise",
            "projection_asset",
            asset_id,
            {"code": current["code"], "version": int(current["version"]) + 1},
        )
    return _asset_view(conn, asset_id)


def approve_asset(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    asset_code: str,
    *,
    approver_code: str,
    approved_on: str,
) -> dict[str, Any]:
    """Sign off the newest asset version, inside its rights window."""
    with mutate(conn):
        asset = get_asset(conn, production_code, asset_code)
        if asset["status"] != "draft":
            raise StateError(
                f"asset {asset['code']} v{asset['version']} is {asset['status']};"
                " only a draft approves",
                code="bad_transition",
            )
        approver = people.get_person(conn, approver_code)
        if approver["status"] != "active":
            raise StateError(f"{approver['code']} is inactive", code="person_inactive")
        day = _day(approved_on, "approved_on")
        if not str(asset["rights_from"]) <= day <= str(asset["rights_until"]):
            raise StateError(
                f"approval on {day} falls outside the rights window"
                f" {asset['rights_from']} to {asset['rights_until']}",
                code="rights_window",
            )
        conn.execute(
            "UPDATE projection_assets SET status = 'approved', approver_person_id = ?,"
            " approved_on = ? WHERE id = ?",
            (approver["id"], day, asset["id"]),
        )
        audit.record(
            conn,
            actor,
            "projection.asset_approve",
            "projection_asset",
            int(asset["id"]),
            {"approver": approver["code"]},
        )
    return _asset_view(conn, int(asset["id"]))


def withdraw_asset(
    conn: sqlite3.Connection, actor: str, production_code: str, asset_code: str
) -> dict[str, Any]:
    """Withdraw the newest version; plotted cues keep it honest."""
    with mutate(conn):
        asset = get_asset(conn, production_code, asset_code)
        if asset["status"] == "withdrawn":
            raise StateError(f"asset {asset['code']} is already withdrawn", code="bad_transition")
        if int(asset["cues"]) > 0:
            raise StateError(
                f"asset {asset['code']} v{asset['version']} still has {asset['cues']} cue(s)",
                code="asset_in_use",
            )
        conn.execute(
            "UPDATE projection_assets SET status = 'withdrawn' WHERE id = ?", (asset["id"],)
        )
        audit.record(
            conn, actor, "projection.asset_withdraw", "projection_asset", int(asset["id"]), {}
        )
    return _asset_view(conn, int(asset["id"]))


def list_assets(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List asset versions by production, code and version."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("a.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("a.status = ?")
        params.append(_choice(status, ASSET_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT a.id FROM projection_assets a
          JOIN productions pr ON pr.id = a.production_id {where}
         ORDER BY pr.code, a.code, a.version
        """,
        params,
    ).fetchall()
    return [_asset_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------- outputs


def _output_view(conn: sqlite3.Connection, output_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT o.*, pr.code AS production_code, pr.title AS production_title,
               s.code AS surface_code, s.kind AS surface_kind,
               s.width_cm AS surface_width_cm, s.height_cm AS surface_height_cm,
               st.code AS stage_code, v.code AS venue_code,
               sv.code AS server_code,
               (SELECT COUNT(*) FROM projection_faults f
                 WHERE f.output_id = o.id AND f.resolved_at IS NULL) AS open_faults,
               (SELECT COUNT(*) FROM projection_cues c
                 WHERE c.output_id = o.id AND c.status != 'cancelled') AS cues,
               (SELECT COUNT(*) FROM projection_calibrations k
                 WHERE k.output_id = o.id) AS calibrations
          FROM projection_outputs o
          JOIN productions pr ON pr.id = o.production_id
          JOIN projection_surfaces s ON s.id = o.surface_id
          JOIN stages st ON st.id = s.stage_id
          JOIN venues v ON v.id = st.venue_id
          JOIN projection_servers sv ON sv.id = o.server_id
         WHERE o.id = ?
        """,
        (output_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"projection output #{output_id} does not exist", code="output_not_found"
        )
    view["required_lumens"] = required_lumens(
        int(view["surface_width_cm"]), int(view["surface_height_cm"])
    )
    return view


def get_output(conn: sqlite3.Connection, production_code: str, output_code: str) -> dict[str, Any]:
    """Fetch one output mapping by production + code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM projection_outputs WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(output_code, "output code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"output {output_code} does not exist on {production['code']}",
            code="output_not_found",
        )
    return _output_view(conn, int(row["id"]))


def add_output(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    venue_code: str,
    stage_code: str,
    surface_code: str,
    server_code: str,
    output_number: int,
    projector_lumens: int,
) -> dict[str, Any]:
    """Map a surface to a server output for one production.

    The server must have that output free and within capacity, the
    surface takes one feed per production, the surface must sit on
    the production's stage when one is assigned, and the projector
    must be bright enough for the surface.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "output code")
        surface = get_surface(conn, venue_code, stage_code, surface_code)
        if surface["status"] != "active":
            raise StateError(
                f"surface {surface['code']} is {surface['status']}", code="surface_unavailable"
            )
        if production["stage_id"] is not None and int(production["stage_id"]) != int(
            surface["stage_id"]
        ):
            raise ValidationError(
                f"surface {surface['code']} is not on {production['code']}'s stage",
                code="stage_mismatch",
            )
        server = get_server(conn, venue_code, server_code)
        if server["status"] != "active":
            raise StateError(
                f"server {server['code']} is {server['status']}", code="server_unavailable"
            )
        output_number = bounded_int(output_number, "output_number", minimum=1, maximum=64)
        if output_number > int(server["output_capacity"]):
            raise ValidationError(
                f"server {server['code']} has {server['output_capacity']} output(s),"
                f" not {output_number}",
                code="output_out_of_range",
            )
        projector_lumens = bounded_int(
            projector_lumens, "projector_lumens", minimum=100, maximum=200_000
        )
        needed = required_lumens(int(surface["width_cm"]), int(surface["height_cm"]))
        if projector_lumens < needed:
            raise ConflictError(
                f"{projector_lumens} lumens will not light {surface['code']}"
                f" ({surface['width_cm']}x{surface['height_cm']} cm needs {needed})",
                code="projector_dim",
            )
        if conn.execute(
            "SELECT 1 FROM projection_outputs WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"output {code} already exists on {production['code']}", code="duplicate_output"
            )
        if conn.execute(
            "SELECT 1 FROM projection_outputs WHERE production_id = ? AND surface_id = ?"
            " AND status != 'retired'",
            (production["id"], surface["id"]),
        ).fetchone():
            raise ConflictError(
                f"surface {surface['code']} already has a feed on {production['code']}",
                code="surface_already_fed",
            )
        clash = conn.execute(
            "SELECT o.code, pr.code AS production_code FROM projection_outputs o"
            " JOIN productions pr ON pr.id = o.production_id"
            " WHERE o.server_id = ? AND o.output_number = ? AND o.status != 'retired'",
            (server["id"], output_number),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"server {server['code']} output {output_number} already feeds"
                f" {clash['code']} on {clash['production_code']}",
                code="output_assigned",
            )
        cursor = conn.execute(
            "INSERT INTO projection_outputs (production_id, code, surface_id, server_id,"
            " output_number, projector_lumens) VALUES (?, ?, ?, ?, ?, ?)",
            (production["id"], code, surface["id"], server["id"], output_number, projector_lumens),
        )
        output_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "projection.output_add",
            "projection_output",
            output_id,
            {"code": code, "surface": surface["code"], "server": server["code"]},
        )
    return _output_view(conn, output_id)


def set_output_status(
    conn: sqlite3.Connection, actor: str, production_code: str, output_code: str, *, status: str
) -> dict[str, Any]:
    """Take an output live, fail it or retire it.

    ``aligned`` is earned through calibration, never set directly,
    and an open fault keeps an output off the air.
    """
    status = _choice(status, OUTPUT_STATUSES, "status")
    with mutate(conn):
        output = get_output(conn, production_code, output_code)
        if status == "aligned":
            raise StateError(
                "aligned is earned by a passing calibration; record one instead",
                code="bad_transition",
            )
        if status not in OUTPUT_TRANSITIONS[str(output["status"])]:
            raise StateError(
                f"output {output['code']} is {output['status']}; it cannot become {status}",
                code="bad_transition",
            )
        if status == "live" and int(output["open_faults"]) > 0:
            raise StateError(
                f"output {output['code']} has {output['open_faults']} open fault(s)",
                code="fault_open",
            )
        conn.execute(
            "UPDATE projection_outputs SET status = ? WHERE id = ?", (status, output["id"])
        )
        audit.record(
            conn,
            actor,
            "projection.output_status",
            "projection_output",
            int(output["id"]),
            {"status": status},
        )
    return _output_view(conn, int(output["id"]))


def list_outputs(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List output mappings by production then code."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("o.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("o.status = ?")
        params.append(_choice(status, OUTPUT_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT o.id FROM projection_outputs o
          JOIN productions pr ON pr.id = o.production_id {where}
         ORDER BY pr.code, o.code
        """,
        params,
    ).fetchall()
    return [_output_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------------- cues


def _cue_view(conn: sqlite3.Connection, cue_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT c.*, pr.code AS production_code, o.code AS output_code,
               s.code AS surface_code, a.code AS asset_code, a.version AS asset_version,
               a.status AS asset_status,
               (SELECT COUNT(*) FROM projection_show_log l
                 WHERE l.cue_id = c.id) AS executions
          FROM projection_cues c
          JOIN productions pr ON pr.id = c.production_id
          JOIN projection_outputs o ON o.id = c.output_id
          JOIN projection_surfaces s ON s.id = o.surface_id
          JOIN projection_assets a ON a.id = c.asset_id
         WHERE c.id = ?
        """,
        (cue_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"projection cue #{cue_id} does not exist", code="cue_not_found")
    view["ends_second"] = (
        int(view["start_second"]) + int(view["duration_seconds"]) + int(view["fade_seconds"])
    )
    return view


def get_cue(conn: sqlite3.Connection, production_code: str, cue_code: str) -> dict[str, Any]:
    """Fetch one content cue by production + code."""
    production = productions.get_production(conn, production_code)
    row = conn.execute(
        "SELECT id FROM projection_cues WHERE production_id = ? AND code = ?",
        (production["id"], clean_code(cue_code, "cue code")),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"cue {cue_code} does not exist on {production['code']}", code="cue_not_found"
        )
    return _cue_view(conn, int(row["id"]))


def _check_asset_fits(asset: dict[str, Any], output: dict[str, Any]) -> None:
    if asset["kind"] in ("live_feed", "test_pattern"):
        return
    surface_w, surface_h = int(output["surface_width_cm"]), int(output["surface_height_cm"])
    asset_w, asset_h = int(asset["width_px"]), int(asset["height_px"])
    # Aspect within 10%: |asset_w*surface_h - surface_w*asset_h| <= 10% of surface_w*asset_h.
    if abs(asset_w * surface_h - surface_w * asset_h) * 10 > surface_w * asset_h:
        raise ConflictError(
            f"asset {asset['code']} is {asset_w}x{asset_h} but surface"
            f" {output['surface_code']} is {surface_w}x{surface_h} cm;"
            " the picture would not fit without cropping",
            code="aspect_mismatch",
        )
    if asset_w < surface_w * 2:
        raise ConflictError(
            f"asset {asset['code']} is {asset_w}px across for a {surface_w} cm surface;"
            " it would look soft from the stalls",
            code="resolution_low",
        )


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    code: str,
    output_code: str,
    asset_code: str,
    start_second: int,
    duration_seconds: int,
    layer: int = 1,
    fade_seconds: int = 0,
    cue_reference: str = "",
    asset_version: int | None = None,
) -> dict[str, Any]:
    """Plot a content cue on an output, layer and timeline checked.

    The asset must be approved and fit the surface; its rights must
    cover the production's announced run when dates are set. One
    layer of one output plays one thing at a time (fade included),
    and no moment composites more than four layers.
    """
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        if production["status"] in productions.FROZEN:
            raise StateError(
                f"production {production['code']} is {production['status']}",
                code="production_frozen",
            )
        code = clean_code(code, "cue code")
        output = get_output(conn, production_code, output_code)
        if output["status"] == "retired":
            raise StateError(f"output {output['code']} is retired", code="bad_transition")
        asset = get_asset(conn, production_code, asset_code, version=asset_version)
        if asset["status"] != "approved":
            raise StateError(
                f"asset {asset['code']} v{asset['version']} is {asset['status']};"
                " only approved media is plotted",
                code="asset_not_approved",
            )
        if production["opens_on"] is not None and str(asset["rights_from"]) > str(
            production["opens_on"]
        ):
            raise StateError(
                f"asset {asset['code']} rights start {asset['rights_from']}, after opening"
                f" {production['opens_on']}",
                code="rights_window",
            )
        if production["closes_on"] is not None and str(asset["rights_until"]) < str(
            production["closes_on"]
        ):
            raise StateError(
                f"asset {asset['code']} rights end {asset['rights_until']}, before closing"
                f" {production['closes_on']}",
                code="rights_window",
            )
        _check_asset_fits(asset, output)
        start_second = bounded_int(start_second, "start_second", minimum=0, maximum=86_400)
        duration_seconds = bounded_int(
            duration_seconds, "duration_seconds", minimum=1, maximum=86_400
        )
        fade_seconds = bounded_int(fade_seconds, "fade_seconds", minimum=0, maximum=600)
        layer = bounded_int(layer, "layer", minimum=1, maximum=MAX_LAYERS)
        if asset["kind"] in ("video", "animation") and duration_seconds > int(
            asset["duration_seconds"]
        ):
            raise ValidationError(
                f"cue runs {duration_seconds}s but asset {asset['code']}"
                f" is only {asset['duration_seconds']}s long",
                code="cue_longer_than_asset",
            )
        ends = start_second + duration_seconds + fade_seconds
        if conn.execute(
            "SELECT 1 FROM projection_cues WHERE production_id = ? AND code = ?",
            (production["id"], code),
        ).fetchone():
            raise ConflictError(
                f"cue {code} already exists on {production['code']}", code="duplicate_cue"
            )
        overlapping = rows_list(
            conn.execute(
                "SELECT * FROM projection_cues WHERE output_id = ? AND status != 'cancelled'"
                " AND start_second < ? AND ? < start_second + duration_seconds + fade_seconds",
                (output["id"], ends, start_second),
            ).fetchall()
        )
        same_layer = [c for c in overlapping if int(c["layer"]) == layer]
        if same_layer:
            raise ConflictError(
                f"layer {layer} of output {output['code']} already plays cue"
                f" {same_layer[0]['code']} at that point in the show",
                code="cue_overlap",
            )
        if len(overlapping) >= MAX_LAYERS:
            raise ConflictError(
                f"output {output['code']} already composites {MAX_LAYERS} layers there",
                code="layer_capacity",
            )
        cursor = conn.execute(
            "INSERT INTO projection_cues (production_id, code, output_id, asset_id,"
            " start_second, duration_seconds, fade_seconds, layer, cue_reference)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                code,
                output["id"],
                asset["id"],
                start_second,
                duration_seconds,
                fade_seconds,
                layer,
                clean_text(cue_reference, "cue_reference", max_length=60, allow_empty=True),
            ),
        )
        cue_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "projection.cue_add",
            "projection_cue",
            cue_id,
            {"code": code, "output": output["code"], "asset": asset["code"]},
        )
    return _cue_view(conn, cue_id)


def set_cue_status(
    conn: sqlite3.Connection, actor: str, production_code: str, cue_code: str, *, status: str
) -> dict[str, Any]:
    """Lock a cue for the run, or cancel a planned one."""
    status = _choice(status, CUE_STATUSES, "status")
    with mutate(conn):
        cue = get_cue(conn, production_code, cue_code)
        allowed = {"planned": ("locked", "cancelled"), "locked": (), "cancelled": ()}
        if status not in allowed[str(cue["status"])]:
            raise StateError(
                f"cue {cue['code']} is {cue['status']}; it cannot become {status}",
                code="bad_transition",
            )
        conn.execute("UPDATE projection_cues SET status = ? WHERE id = ?", (status, cue["id"]))
        audit.record(
            conn,
            actor,
            "projection.cue_status",
            "projection_cue",
            int(cue["id"]),
            {"status": status},
        )
    return _cue_view(conn, int(cue["id"]))


def list_cues(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List content cues in show order."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("c.status = ?")
        params.append(_choice(status, CUE_STATUSES, "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT c.id FROM projection_cues c
          JOIN productions pr ON pr.id = c.production_id {where}
         ORDER BY pr.code, c.start_second, c.layer, c.code
        """,
        params,
    ).fetchall()
    return [_cue_view(conn, int(row["id"])) for row in rows]


# --------------------------------------------------------------- calibration


def _calibration_view(conn: sqlite3.Connection, calibration_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT k.*, o.code AS output_code, pr.code AS production_code,
               pe.code AS calibrated_by_code
          FROM projection_calibrations k
          JOIN projection_outputs o ON o.id = k.output_id
          JOIN productions pr ON pr.id = o.production_id
          JOIN people pe ON pe.id = k.calibrated_by_person_id
         WHERE k.id = ?
        """,
        (calibration_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"calibration #{calibration_id} does not exist", code="calibration_not_found"
        )
    return view


def record_calibration(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    output_code: str,
    *,
    calibrated_by_code: str,
    calibrated_at: str,
    result: str,
    brightness_percent: int,
    focus_percent: int,
    alignment_percent: int,
    notes: str = "",
) -> dict[str, Any]:
    """Record an alignment/calibration pass or fail for an output.

    A pass needs every score at the gate and no open fault; it
    earns ``aligned``. A fail knocks the output to ``failed``.
    """
    with mutate(conn):
        output = get_output(conn, production_code, output_code)
        if output["status"] == "retired":
            raise StateError(f"output {output['code']} is retired", code="bad_transition")
        result = _choice(result, CALIBRATION_RESULTS, "result")
        scores = {
            "brightness_percent": bounded_int(
                brightness_percent, "brightness_percent", minimum=0, maximum=100
            ),
            "focus_percent": bounded_int(focus_percent, "focus_percent", minimum=0, maximum=100),
            "alignment_percent": bounded_int(
                alignment_percent, "alignment_percent", minimum=0, maximum=100
            ),
        }
        if result == "pass":
            weak = [name for name, score in scores.items() if score < MIN_CALIBRATION_SCORE]
            if weak:
                raise StateError(
                    f"calibration cannot pass with {', '.join(weak)} below"
                    f" {MIN_CALIBRATION_SCORE}%",
                    code="calibration_weak",
                )
            if int(output["open_faults"]) > 0:
                raise StateError(
                    f"output {output['code']} has open faults; resolve them first",
                    code="fault_open",
                )
        calibrator = people.get_person(conn, calibrated_by_code)
        if calibrator["status"] != "active":
            raise StateError(f"{calibrator['code']} is inactive", code="person_inactive")
        moment = parse_datetime(calibrated_at, "calibrated_at")
        cursor = conn.execute(
            "INSERT INTO projection_calibrations (output_id, calibrated_by_person_id,"
            " calibrated_at, result, brightness_percent, focus_percent, alignment_percent, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                output["id"],
                calibrator["id"],
                format_datetime(moment),
                result,
                scores["brightness_percent"],
                scores["focus_percent"],
                scores["alignment_percent"],
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        calibration_id = int(cursor.lastrowid or 0)
        if result == "fail":
            conn.execute(
                "UPDATE projection_outputs SET status = 'failed' WHERE id = ?", (output["id"],)
            )
        elif output["status"] != "live":
            conn.execute(
                "UPDATE projection_outputs SET status = 'aligned' WHERE id = ?", (output["id"],)
            )
        audit.record(
            conn,
            actor,
            "projection.calibration_record",
            "projection_calibration",
            calibration_id,
            {"output": output["code"], "result": result},
        )
    return _calibration_view(conn, calibration_id)


def list_calibrations(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> list[dict[str, Any]]:
    """List calibration records, most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("o.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT k.id FROM projection_calibrations k
          JOIN projection_outputs o ON o.id = k.output_id {where}
         ORDER BY k.calibrated_at DESC, k.id DESC
        """,
        params,
    ).fetchall()
    return [_calibration_view(conn, int(row["id"])) for row in rows]


# -------------------------------------------------------------------- faults


def _fault_view(conn: sqlite3.Connection, fault_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT f.*, o.code AS output_code, pr.code AS production_code,
               pf.starts_at AS performance_starts_at
          FROM projection_faults f
          JOIN projection_outputs o ON o.id = f.output_id
          JOIN productions pr ON pr.id = o.production_id
          LEFT JOIN performances pf ON pf.id = f.performance_id
         WHERE f.id = ?
        """,
        (fault_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"projection fault #{fault_id} does not exist", code="fault_not_found")
    return view


def report_fault(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    output_code: str,
    *,
    severity: str,
    description: str,
    reported_at: str,
    performance_id: int | None = None,
) -> dict[str, Any]:
    """Open a fault; high and critical faults fail the output."""
    with mutate(conn):
        output = get_output(conn, production_code, output_code)
        if output["status"] == "retired":
            raise StateError(f"output {output['code']} is retired", code="bad_transition")
        severity = _choice(severity, FAULT_SEVERITIES, "severity")
        if performance_id is not None:
            performance = _performance(conn, performance_id)
            if int(performance["production_id"]) != int(output["production_id"]):
                raise ValidationError(
                    "the performance belongs to a different production",
                    code="performance_mismatch",
                )
        moment = parse_datetime(reported_at, "reported_at")
        cursor = conn.execute(
            "INSERT INTO projection_faults (output_id, performance_id, severity,"
            " description, reported_at) VALUES (?, ?, ?, ?, ?)",
            (
                output["id"],
                performance_id,
                severity,
                clean_text(description, "description", max_length=1000),
                format_datetime(moment),
            ),
        )
        fault_id = int(cursor.lastrowid or 0)
        if severity in ("high", "critical") and output["status"] in ("planned", "aligned", "live"):
            conn.execute(
                "UPDATE projection_outputs SET status = 'failed' WHERE id = ?", (output["id"],)
            )
        audit.record(
            conn,
            actor,
            "projection.fault_report",
            "projection_fault",
            fault_id,
            {"output": output["code"], "severity": severity},
        )
    return _fault_view(conn, fault_id)


def resolve_fault(
    conn: sqlite3.Connection, actor: str, fault_id: int, *, resolved_at: str, resolution: str
) -> dict[str, Any]:
    """Resolve a fault in writing, unblocking the output."""
    with mutate(conn):
        fault = _fault_view(conn, fault_id)
        if fault["resolved_at"] is not None:
            raise StateError(f"fault #{fault_id} is already resolved", code="bad_transition")
        moment = parse_datetime(resolved_at, "resolved_at")
        if format_datetime(moment) < str(fault["reported_at"]):
            raise ValidationError("resolution cannot predate the report", code="bad_time")
        conn.execute(
            "UPDATE projection_faults SET resolved_at = ?, resolution = ? WHERE id = ?",
            (
                format_datetime(moment),
                clean_text(resolution, "resolution", max_length=1000),
                fault_id,
            ),
        )
        audit.record(conn, actor, "projection.fault_resolve", "projection_fault", fault_id, {})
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
        clauses.append("o.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if open_only:
        clauses.append("f.resolved_at IS NULL")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT f.id FROM projection_faults f
          JOIN projection_outputs o ON o.id = f.output_id {where}
         ORDER BY f.resolved_at IS NOT NULL, f.reported_at, f.id
        """,
        params,
    ).fetchall()
    return [_fault_view(conn, int(row["id"])) for row in rows]


# ----------------------------------------------------------------- show log


def _log_view(conn: sqlite3.Connection, log_id: int) -> dict[str, Any]:
    row = conn.execute(
        """
        SELECT l.*, c.code AS cue_code, pr.code AS production_code,
               o.code AS output_code, pf.starts_at AS performance_starts_at
          FROM projection_show_log l
          JOIN projection_cues c ON c.id = l.cue_id
          JOIN productions pr ON pr.id = c.production_id
          JOIN projection_outputs o ON o.id = c.output_id
          JOIN performances pf ON pf.id = l.performance_id
         WHERE l.id = ?
        """,
        (log_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"show log entry #{log_id} does not exist", code="log_not_found")
    return view


def log_execution(
    conn: sqlite3.Connection,
    actor: str,
    production_code: str,
    cue_code: str,
    *,
    performance_id: int,
    outcome: str,
    executed_at: str,
    notes: str = "",
) -> dict[str, Any]:
    """Log one cue at one performance, with every gate checked.

    The output must be aligned or live, the asset's rights must
    cover the performance date, and a failed execution opens a
    fault on the output automatically.
    """
    with mutate(conn):
        cue = get_cue(conn, production_code, cue_code)
        if cue["status"] == "cancelled":
            raise StateError(f"cue {cue['code']} is cancelled", code="bad_transition")
        outcome = _choice(outcome, EXECUTION_OUTCOMES, "outcome")
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(cue["production_id"]):
            raise ValidationError(
                "the performance belongs to a different production", code="performance_mismatch"
            )
        if performance["status"] in ("cancelled", "postponed"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']}",
                code="performance_final",
            )
        output = _output_view(conn, int(cue["output_id"]))
        if output["status"] not in ("aligned", "live"):
            raise StateError(
                f"output {output['code']} is {output['status']}; calibrate it before the show",
                code="output_not_aligned",
            )
        asset = _asset_view(conn, int(cue["asset_id"]))
        show_day = str(performance["starts_at"])[:10]
        if not str(asset["rights_from"]) <= show_day <= str(asset["rights_until"]):
            raise StateError(
                f"asset {asset['code']} rights {asset['rights_from']} to {asset['rights_until']}"
                f" do not cover {show_day}",
                code="rights_window",
            )
        if conn.execute(
            "SELECT 1 FROM projection_show_log WHERE cue_id = ? AND performance_id = ?",
            (cue["id"], performance_id),
        ).fetchone():
            raise ConflictError(
                f"cue {cue['code']} is already logged for performance #{performance_id}",
                code="execution_already_logged",
            )
        moment = parse_datetime(executed_at, "executed_at")
        cursor = conn.execute(
            "INSERT INTO projection_show_log (cue_id, performance_id, outcome, executed_at, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                cue["id"],
                performance_id,
                outcome,
                format_datetime(moment),
                clean_text(notes, "notes", max_length=500, allow_empty=True),
            ),
        )
        log_id = int(cursor.lastrowid or 0)
        fault_id = None
        if outcome == "failed":
            cursor = conn.execute(
                "INSERT INTO projection_faults (output_id, performance_id, severity,"
                " description, reported_at) VALUES (?, ?, 'high', ?, ?)",
                (
                    output["id"],
                    performance_id,
                    clean_text(notes, "notes", max_length=500, allow_empty=True)
                    or f"cue {cue['code']} failed at performance #{performance_id}",
                    format_datetime(moment),
                ),
            )
            fault_id = int(cursor.lastrowid or 0)
            conn.execute(
                "UPDATE projection_outputs SET status = 'failed' WHERE id = ?", (output["id"],)
            )
        audit.record(
            conn,
            actor,
            "projection.execution_log",
            "projection_show_log",
            log_id,
            {"cue": cue["code"], "outcome": outcome, "fault_id": fault_id},
        )
    result = _log_view(conn, log_id)
    result["fault_id"] = fault_id
    return result


def list_executions(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    outcome: str | None = None,
) -> list[dict[str, Any]]:
    """List show-log entries, most recent first."""
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("c.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if outcome is not None:
        clauses.append("l.outcome = ?")
        params.append(_choice(outcome, EXECUTION_OUTCOMES, "outcome"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT l.id FROM projection_show_log l
          JOIN projection_cues c ON c.id = l.cue_id {where}
         ORDER BY l.executed_at DESC, l.id DESC
        """,
        params,
    ).fetchall()
    return [_log_view(conn, int(row["id"])) for row in rows]


# ------------------------------------------------------------------ reports


def production_plan(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """The video plan: outputs, assets, cues, money and stale media."""
    production = productions.get_production(conn, production_code)
    outputs = list_outputs(conn, production_code=production_code)
    assets = list_assets(conn, production_code=production_code)
    cues = list_cues(conn, production_code=production_code)
    server_ids = {int(o["server_id"]) for o in outputs if o["status"] != "retired"}
    weekly_hire = sum(
        int(
            conn.execute(
                "SELECT hire_cents_per_week FROM projection_servers WHERE id = ?", (server_id,)
            ).fetchone()["hire_cents_per_week"]
        )
        for server_id in server_ids
    )
    return {
        "production_code": production["code"],
        "title": production["title"],
        "outputs": outputs,
        "assets": assets,
        "cues": [c for c in cues if c["status"] != "cancelled"],
        "approved_assets": sum(1 for a in assets if a["status"] == "approved"),
        "licence_cents": sum(int(a["licence_cents"]) for a in assets if a["status"] == "approved"),
        "weekly_hire_cents": weekly_hire,
        "open_faults": sum(int(o["open_faults"]) for o in outputs),
        "superseded_assets_with_cues": [
            f"{a['code']} v{a['version']}"
            for a in assets
            if a["status"] == "superseded" and int(a["cues"]) > 0
        ],
        "show_seconds_covered": sum(
            int(c["duration_seconds"]) for c in cues if c["status"] != "cancelled"
        ),
    }


def server_load(conn: sqlite3.Connection, *, venue_code: str | None = None) -> dict[str, Any]:
    """Playback servers against capacity, with weekly hire."""
    servers = list_servers(conn, venue_code=venue_code)
    return {
        "servers": servers,
        "outputs_used": sum(int(s["outputs_used"]) for s in servers),
        "outputs_capacity": sum(int(s["output_capacity"]) for s in servers),
        "weekly_hire_cents": sum(
            int(s["hire_cents_per_week"]) for s in servers if s["status"] == "active"
        ),
        "full_servers": [s["code"] for s in servers if int(s["outputs_free"]) == 0],
    }


def readiness(
    conn: sqlite3.Connection, production_code: str, *, performance_id: int
) -> dict[str, Any]:
    """Can video open this performance? Every blocker named.

    Each live output must be aligned or live with a passing
    calibration on record and no open faults, and every plotted
    cue's asset rights must cover the performance date.
    """
    production = productions.get_production(conn, production_code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(production["id"]):
        raise ValidationError(
            "the performance belongs to a different production", code="performance_mismatch"
        )
    show_day = str(performance["starts_at"])[:10]
    blockers: list[str] = []
    entries: list[dict[str, Any]] = []
    for output in list_outputs(conn, production_code=production_code):
        if output["status"] == "retired":
            continue
        latest = conn.execute(
            "SELECT * FROM projection_calibrations WHERE output_id = ?"
            " ORDER BY calibrated_at DESC, id DESC LIMIT 1",
            (output["id"],),
        ).fetchone()
        calibration = row_dict(latest)
        problems: list[str] = []
        if output["status"] not in ("aligned", "live"):
            problems.append(f"output is {output['status']}")
        if calibration is None:
            problems.append("never calibrated")
        elif calibration["result"] != "pass":
            problems.append("latest calibration failed")
        if int(output["open_faults"]) > 0:
            problems.append(f"{output['open_faults']} open fault(s)")
        entries.append(
            {
                "output_code": output["code"],
                "surface_code": output["surface_code"],
                "server_code": output["server_code"],
                "status": output["status"],
                "latest_calibration": calibration,
                "problems": problems,
            }
        )
        blockers.extend(f"{output['code']}: {problem}" for problem in problems)
    for cue in list_cues(conn, production_code=production_code):
        if cue["status"] == "cancelled":
            continue
        asset = _asset_view(conn, int(cue["asset_id"]))
        if not str(asset["rights_from"]) <= show_day <= str(asset["rights_until"]):
            blockers.append(f"{cue['code']}: asset {asset['code']} rights do not cover {show_day}")
        if asset["status"] == "superseded":
            blockers.append(
                f"{cue['code']}: plotted against superseded {asset['code']}" f" v{asset['version']}"
            )
    return {
        "production_code": production["code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "ready": not blockers,
        "blockers": blockers,
        "outputs": entries,
    }
