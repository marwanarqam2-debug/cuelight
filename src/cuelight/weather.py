"""Outdoor weather operations: forecasts, limits, holds and decisions.

Open-air and exposed stages live or die by the weather, so Cuelight
keeps the whole loop in one place. A **source** (an on-site station, a
forecast service, a lightning detector, or a named human taking manual
readings) belongs to a venue and is checked like any other plant: a
failed check puts it into maintenance and it stops feeding decisions
until a pass is recorded.

**Forecast snapshots** carry an issued-at time and a valid window.
A newer forecast from the same source for the same window supersedes
the older one -- history is kept, only the current snapshot feeds an
assessment, and a stale re-issue is refused. **Observations** are
point readings; a lightning observation inside a performance's radius
automatically opens a **hold** on every live performance at the venue.

**Limits** are per stage, per production, or per production-on-stage
(most specific wins), with defaults by stage type when nothing is set:
an outdoor stage is strict, a black box mostly cares about travel and
loading. An **assessment** compares the latest current forecast
overlapping the performance window and the latest fresh observation
against those limits and answers green, amber or red with explicit
reasons -- every breach and every near-miss is named with its value
and its limit. Nothing on record is amber, never green: no data is
not the same as good weather.

The **decision log** records proceed / delay / interval extension /
postpone / cancel / move indoors with a decider and a rationale.
Lightning inside the radius forces a hold: proceed is refused
outright, override or not, until the hold is cleared. A red
assessment can only proceed with a named override and a reason.
Decisions act: a delay moves the curtain, postponing parks the
performance, cancelling refunds every sold ticket in full (fee
included, exactly like a box-office cancellation), moving indoors
re-homes the performance on a free indoor stage with room for the
house already sold. Every decision snapshots the refund exposure at
that moment and raises audience-communication tasks per channel with
due times. A postponed performance can be offered **reschedule
proposals** -- the next genuinely free slots on the same stage --
and accepting one moves the performance and tells the audience.

An **all-clear** needs evidence: the clear period must have elapsed
since the last within-radius lightning observation and a later
observation must confirm lightning is beyond the radius (or gone).
Reports cover decision history, forecast-versus-observed accuracy,
hold durations, upcoming at-risk performances, source health and
the overdue communications backlog.

Scaled integers everywhere, never floats: wind and gusts in tenths
of a km/h, rain in tenths of a millimetre, temperatures in tenths
of a degree Celsius, lightning distance in tenths of a kilometre,
rain probability in basis points, money in integer USD cents.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta
from typing import Any

from cuelight import audit, boxoffice, diary, productions, records, venues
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
from cuelight.validation import choice as _choice

SOURCE_KINDS = ("station", "forecast_service", "lightning_detector", "manual", "other")
SOURCE_STATUSES = ("active", "maintenance", "retired")
CHECK_OUTCOMES = ("pass", "fail")
CONDITIONS = ("clear", "cloudy", "rain", "storm", "snow", "fog", "heat", "other")
FORECAST_SOURCES = ("station", "forecast_service", "manual", "other")
OBSERVATION_SOURCES = ("station", "lightning_detector", "manual", "other")
LEVELS = ("green", "amber", "red")
DECISIONS = (
    "proceed",
    "delay",
    "interval_extension",
    "postpone",
    "cancel",
    "move_indoors",
    "reschedule",
)
HOLD_KINDS = ("lightning", "wind", "rain", "other")
CHANNELS = (
    "email",
    "sms",
    "website",
    "social",
    "venue_signage",
    "box_office_phone",
    "press",
)
TASK_STATUSES = ("pending", "done", "waived")
PROPOSAL_STATUSES = ("proposed", "accepted", "rejected", "superseded")
DECISION_CHANNELS: dict[str, tuple[str, ...]] = {
    "proceed": (),
    "delay": ("venue_signage", "social", "website"),
    "interval_extension": ("venue_signage",),
    "postpone": ("email", "sms", "website", "social", "box_office_phone"),
    "cancel": ("email", "sms", "website", "social", "box_office_phone", "press"),
    "move_indoors": ("email", "sms", "website", "venue_signage"),
    "reschedule": ("email", "sms", "website"),
}
DECISION_DUE_MINUTES = {
    "proceed": 0,
    "delay": 15,
    "interval_extension": 5,
    "postpone": 60,
    "cancel": 60,
    "move_indoors": 60,
    "reschedule": 120,
}
# Defaults by stage type: exposed stages are strict, indoor stages
# mostly guard travel, loading and the audience's journey home.
STAGE_DEFAULTS: dict[str, dict[str, int]] = {
    "outdoor": {
        "max_wind_kph_x10": 400,
        "max_gust_kph_x10": 600,
        "max_rain_probability_bp": 7000,
        "max_rain_mm_x10": 50,
        "lightning_radius_km_x10": 100,
        "min_temp_c_x10": 50,
        "max_temp_c_x10": 350,
        "max_aqi": 150,
        "amber_fraction_bp": 8000,
        "clear_period_minutes": 30,
    },
    "thrust": {
        "max_wind_kph_x10": 500,
        "max_gust_kph_x10": 750,
        "max_rain_probability_bp": 8000,
        "max_rain_mm_x10": 80,
        "lightning_radius_km_x10": 80,
        "min_temp_c_x10": 0,
        "max_temp_c_x10": 380,
        "max_aqi": 175,
        "amber_fraction_bp": 8000,
        "clear_period_minutes": 30,
    },
    "in_the_round": {
        "max_wind_kph_x10": 500,
        "max_gust_kph_x10": 750,
        "max_rain_probability_bp": 8000,
        "max_rain_mm_x10": 80,
        "lightning_radius_km_x10": 80,
        "min_temp_c_x10": 0,
        "max_temp_c_x10": 380,
        "max_aqi": 175,
        "amber_fraction_bp": 8000,
        "clear_period_minutes": 30,
    },
    "proscenium": {
        "max_wind_kph_x10": 600,
        "max_gust_kph_x10": 900,
        "max_rain_probability_bp": 9000,
        "max_rain_mm_x10": 120,
        "lightning_radius_km_x10": 60,
        "min_temp_c_x10": -50,
        "max_temp_c_x10": 400,
        "max_aqi": 200,
        "amber_fraction_bp": 8000,
        "clear_period_minutes": 20,
    },
    "black_box": {
        "max_wind_kph_x10": 600,
        "max_gust_kph_x10": 900,
        "max_rain_probability_bp": 9000,
        "max_rain_mm_x10": 120,
        "lightning_radius_km_x10": 60,
        "min_temp_c_x10": -50,
        "max_temp_c_x10": 400,
        "max_aqi": 200,
        "amber_fraction_bp": 8000,
        "clear_period_minutes": 20,
    },
}
LIMIT_FIELDS = (
    "max_wind_kph_x10",
    "max_gust_kph_x10",
    "max_rain_probability_bp",
    "max_rain_mm_x10",
    "lightning_radius_km_x10",
    "min_temp_c_x10",
    "max_temp_c_x10",
    "max_aqi",
    "amber_fraction_bp",
    "clear_period_minutes",
)
OBSERVATION_FRESH_MINUTES = 360
FORECAST_STALE_HOURS = 72
ASSESSMENT_STALE_HOURS = 12
SOURCE_CHECK_DAYS = 90
LEVEL_RANK = {"green": 0, "amber": 1, "red": 2}


def _fmt_x10(value: int, unit: str) -> str:
    sign = "-" if value < 0 else ""
    absolute = abs(value)
    return f"{sign}{absolute // 10}.{absolute % 10}{unit}"


# Explicit allowlists for the SQL identifiers this
# module interpolates (see cuelight.records).
_CODE_TABLES = frozenset({"weather_sources"})
_LIST_FROM = frozenset(
    {
        "weather_assessments",
        "weather_comm_tasks",
        "weather_decisions",
        "weather_forecasts",
        "weather_holds",
        "weather_limits",
        "weather_observations",
        "weather_reschedule_proposals",
        "weather_sources",
    }
)
_LIST_ORDERS = frozenset(
    {
        "assessed_at DESC, id DESC",
        "code",
        "decided_at DESC, id DESC",
        "decided_at, id",
        "due_at, id",
        "id",
        "observed_at DESC, id DESC",
        "performance_id, rank, id",
        "started_at DESC, id DESC",
        "valid_from DESC, issued_at DESC, id DESC",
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


def _scaled(value: int, field: str, minimum: int, maximum: int) -> int:
    return bounded_int(value, field, minimum=minimum, maximum=maximum)


def _readings(
    *,
    wind_kph_x10: int,
    gust_kph_x10: int,
    rain_mm_x10: int,
    lightning_km_x10: int | None,
    aqi: int | None,
) -> None:
    _scaled(wind_kph_x10, "wind_kph_x10", 0, 2000)
    _scaled(gust_kph_x10, "gust_kph_x10", 0, 3000)
    if gust_kph_x10 < wind_kph_x10:
        raise ValidationError("gust must be at least the sustained wind", code="gust_below_wind")
    _scaled(rain_mm_x10, "rain_mm_x10", 0, 2000)
    if lightning_km_x10 is not None:
        _scaled(lightning_km_x10, "lightning_km_x10", 0, 1000)
    if aqi is not None:
        _scaled(aqi, "aqi", 0, 1000)


def _performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Performance view plus its stage type (for default limits)."""
    performance = boxoffice.get_performance(conn, performance_id)
    stage = conn.execute(
        "SELECT stage_type, venue_id FROM stages WHERE id = ?", (performance["stage_id"],)
    ).fetchone()
    performance["stage_type"] = stage["stage_type"]
    performance["venue_id"] = int(stage["venue_id"])
    return performance


# -------------------------------------------------------------------- sources


def _source_view(conn: sqlite3.Connection, source_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, v.code AS venue_code FROM weather_sources s"
        " JOIN venues v ON v.id = s.venue_id WHERE s.id = ?",
        (source_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"source #{source_id} does not exist", code="source_not_found")
    counts = conn.execute(
        "SELECT"
        " (SELECT COUNT(*) FROM weather_forecasts WHERE source_id = ?) AS forecasts,"
        " (SELECT COUNT(*) FROM weather_observations WHERE source_id = ?) AS observations,"
        " (SELECT MAX(issued_at) FROM weather_forecasts WHERE source_id = ?)"
        "   AS latest_forecast_at,"
        " (SELECT MAX(observed_at) FROM weather_observations WHERE source_id = ?)"
        "   AS latest_observation_at",
        (source_id, source_id, source_id, source_id),
    ).fetchone()
    view.update(dict(counts))
    return view


def _source_views(conn: sqlite3.Connection, source_ids: list[int]) -> list[dict[str, Any]]:
    """Batch form of :func:`_source_view`, same views in id order.

    One query with grouped forecast/observation aggregates instead
    of two queries per source; ids come from the listing query, so
    every id resolves (a missing row is simply absent, which the
    per-row view would have raised on -- unreachable from
    ``list_sources``).
    """
    if not source_ids:
        return []
    marks = ", ".join("?" for _ in source_ids)
    rows = conn.execute(
        "SELECT s.*, v.code AS venue_code,"
        " COALESCE(f.forecasts, 0) AS forecasts,"
        " COALESCE(o.observations, 0) AS observations,"
        " f.latest_forecast_at, o.latest_observation_at"
        " FROM weather_sources s JOIN venues v ON v.id = s.venue_id"
        " LEFT JOIN (SELECT source_id, COUNT(*) AS forecasts,"
        "   MAX(issued_at) AS latest_forecast_at FROM weather_forecasts"
        f"   WHERE source_id IN ({marks}) GROUP BY source_id) f ON f.source_id = s.id"
        " LEFT JOIN (SELECT source_id, COUNT(*) AS observations,"
        "   MAX(observed_at) AS latest_observation_at FROM weather_observations"
        f"   WHERE source_id IN ({marks}) GROUP BY source_id) o ON o.source_id = s.id"
        f" WHERE s.id IN ({marks})",
        (*source_ids, *source_ids, *source_ids),
    ).fetchall()
    by_id = {int(row["id"]): dict(row) for row in rows}
    return [by_id[source_id] for source_id in source_ids if source_id in by_id]


def get_source(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one weather source by code."""
    return _source_view(conn, int(_by_code(conn, "weather_sources", code, "source")["id"]))


def add_source(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    venue_code: str,
    kind: str = "station",
    provider: str = "",
    location: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Register a weather station/source at a venue."""
    source_code = clean_code(code, "source code")
    _choice(kind, SOURCE_KINDS, "kind")
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if venue["status"] == "closed":
            raise StateError(f"venue {venue['code']} is closed", code="venue_closed")
        _check_unique(conn, "weather_sources", source_code, "source")
        cursor = conn.execute(
            "INSERT INTO weather_sources (code, name, venue_id, kind, provider,"
            " location, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                source_code,
                clean_text(name, "name", max_length=120),
                venue["id"],
                kind,
                clean_text(provider, "provider", max_length=120, allow_empty=True),
                clean_text(location, "location", max_length=200, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        source_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "weather.source_add",
            "weather_source",
            source_id,
            {"code": source_code, "venue": venue["code"], "kind": kind},
        )
    return _source_view(conn, source_id)


def list_sources(
    conn: sqlite3.Connection, *, venue_code: str | None = None, status: str | None = None
) -> list[dict[str, Any]]:
    """List weather sources, optionally by venue/status."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, SOURCE_STATUSES, "status"))
    return _list(
        conn,
        "weather_sources",
        clauses,
        params,
        "code",
        lambda i: _source_view(conn, i),
        batch_view=lambda ids: _source_views(conn, ids),
    )


def set_source_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    note: str = "",
) -> dict[str, Any]:
    """Move a source between active / maintenance / retired.

    Retiring needs a note and is terminal; a source cannot return to
    active from maintenance by fiat -- it needs a passing check, so
    the evidence trail stays honest.
    """
    _choice(status, SOURCE_STATUSES, "status")
    with mutate(conn):
        source = get_source(conn, code)
        stamp = parse_date(on, "on").isoformat()
        if source["status"] == status:
            raise StateError(f"{source['code']} is already {status}", code="no_change")
        if source["status"] == "retired":
            raise StateError(f"{source['code']} is retired", code="source_retired")
        if status == "active" and source["status"] == "maintenance":
            raise StateError(
                "a source in maintenance returns via a passing check, not a status flip",
                code="needs_check",
            )
        if status == "retired" and not note.strip():
            raise ValidationError("retiring a source needs a note", code="note_required")
        conn.execute(
            "UPDATE weather_sources SET status = ?, status_on = ?, status_note = ?" " WHERE id = ?",
            (
                status,
                stamp,
                clean_text(note, "note", max_length=1000, allow_empty=True),
                source["id"],
            ),
        )
        audit.record(
            conn,
            actor,
            "weather.source_status",
            "weather_source",
            int(source["id"]),
            {"from": source["status"], "to": status},
        )
    return _source_view(conn, int(source["id"]))


def check_source(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    checked_at: str,
    outcome: str,
    findings: str = "",
) -> dict[str, Any]:
    """Record a source check; fail sends it to maintenance, pass restores."""
    _choice(outcome, CHECK_OUTCOMES, "outcome")
    with mutate(conn):
        source = get_source(conn, code)
        if source["status"] == "retired":
            raise StateError(f"{source['code']} is retired", code="source_retired")
        moment = parse_datetime(checked_at, "checked_at")
        if outcome == "fail" and not findings.strip():
            raise ValidationError("a failed check needs findings", code="findings_required")
        cursor = conn.execute(
            "INSERT INTO weather_source_checks (source_id, checked_at, checked_by,"
            " outcome, findings) VALUES (?, ?, ?, ?, ?)",
            (
                source["id"],
                format_datetime(moment),
                clean_text(actor, "checked_by", max_length=120),
                outcome,
                clean_text(findings, "findings", max_length=1000, allow_empty=True),
            ),
        )
        new_status = "active" if outcome == "pass" else "maintenance"
        conn.execute(
            "UPDATE weather_sources SET status = ?, last_checked_at = ? WHERE id = ?",
            (new_status, format_datetime(moment), source["id"]),
        )
        audit.record(
            conn,
            actor,
            "weather.source_check",
            "weather_source",
            int(source["id"]),
            {"outcome": outcome, "check_id": int(cursor.lastrowid or 0)},
        )
    return _source_view(conn, int(source["id"]))


def list_source_checks(conn: sqlite3.Connection, code: str) -> list[dict[str, Any]]:
    """List a source's checks, newest first."""
    source = get_source(conn, code)
    rows = conn.execute(
        "SELECT c.*, s.code AS source_code FROM weather_source_checks c"
        " JOIN weather_sources s ON s.id = c.source_id"
        " WHERE c.source_id = ? ORDER BY c.checked_at DESC, c.id DESC",
        (source["id"],),
    ).fetchall()
    return rows_list(rows)


def _require_source(
    conn: sqlite3.Connection, code: str, allowed_kinds: tuple[str, ...], purpose: str
) -> dict[str, Any]:
    source = get_source(conn, code)
    if source["status"] != "active":
        raise StateError(
            f"source {source['code']} is {source['status']} and cannot feed {purpose}",
            code="source_not_active",
        )
    if source["kind"] not in allowed_kinds:
        raise StateError(
            f"a {source['kind']} source cannot supply {purpose}",
            code="source_kind",
        )
    return source


# ------------------------------------------------------------------ forecasts


def _forecast_view(conn: sqlite3.Connection, forecast_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, s.code AS source_code, v.code AS venue_code"
        " FROM weather_forecasts f"
        " JOIN weather_sources s ON s.id = f.source_id"
        " JOIN venues v ON v.id = f.venue_id WHERE f.id = ?",
        (forecast_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"forecast #{forecast_id} does not exist", code="forecast_not_found")
    return view


def get_forecast(conn: sqlite3.Connection, forecast_id: int) -> dict[str, Any]:
    """Fetch one forecast snapshot."""
    return _forecast_view(conn, forecast_id)


def record_forecast(
    conn: sqlite3.Connection,
    actor: str,
    *,
    source_code: str,
    issued_at: str,
    valid_from: str,
    valid_to: str,
    condition: str = "cloudy",
    wind_kph_x10: int = 0,
    gust_kph_x10: int = 0,
    rain_probability_bp: int = 0,
    rain_mm_x10: int = 0,
    temp_min_c_x10: int = 150,
    temp_max_c_x10: int = 250,
    lightning_km_x10: int | None = None,
    aqi: int | None = None,
    summary: str = "",
) -> dict[str, Any]:
    """Record a forecast snapshot, superseding the same window's older one.

    Supersession is per source and valid window: the newer issue wins,
    the older snapshot is kept as history, and re-issuing an older or
    equal snapshot for a window that already has a newer one is a
    stale-forecast conflict rather than a silent rollback.
    """
    _choice(condition, CONDITIONS, "condition")
    _readings(
        wind_kph_x10=wind_kph_x10,
        gust_kph_x10=gust_kph_x10,
        rain_mm_x10=rain_mm_x10,
        lightning_km_x10=lightning_km_x10,
        aqi=aqi,
    )
    _scaled(rain_probability_bp, "rain_probability_bp", 0, 10_000)
    _scaled(temp_min_c_x10, "temp_min_c_x10", -600, 600)
    _scaled(temp_max_c_x10, "temp_max_c_x10", -600, 600)
    if temp_max_c_x10 < temp_min_c_x10:
        raise ValidationError("temp_max must be at least temp_min", code="bad_temp_range")
    if rain_mm_x10 > 0 and rain_probability_bp == 0:
        raise ValidationError(
            "forecast rain amount with zero rain probability is inconsistent",
            code="rain_inconsistent",
        )
    with mutate(conn):
        source = _require_source(conn, source_code, FORECAST_SOURCES, "forecasts")
        issued = parse_datetime(issued_at, "issued_at")
        starts = parse_datetime(valid_from, "valid_from")
        ends = parse_datetime(valid_to, "valid_to")
        if ends <= starts:
            raise ValidationError("valid_to must follow valid_from", code="bad_window")
        if ends - starts > timedelta(days=14):
            raise ValidationError("a forecast window may span at most 14 days", code="bad_window")
        if issued > ends:
            raise ValidationError("a forecast cannot be issued after its window", code="bad_window")
        previous = conn.execute(
            "SELECT id, issued_at FROM weather_forecasts"
            " WHERE source_id = ? AND valid_from = ? AND valid_to = ?"
            " AND status = 'current'",
            (source["id"], format_datetime(starts), format_datetime(ends)),
        ).fetchone()
        if previous is not None and str(previous["issued_at"]) >= format_datetime(issued):
            raise ConflictError(
                f"{source['code']} already has a forecast for that window issued"
                f" {previous['issued_at']}; this one is stale",
                code="stale_forecast",
            )
        cursor = conn.execute(
            "INSERT INTO weather_forecasts (source_id, venue_id, issued_at,"
            " valid_from, valid_to, condition, wind_kph_x10, gust_kph_x10,"
            " rain_probability_bp, rain_mm_x10, temp_min_c_x10, temp_max_c_x10,"
            " lightning_km_x10, aqi, summary, recorded_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source["id"],
                source["venue_id"],
                format_datetime(issued),
                format_datetime(starts),
                format_datetime(ends),
                condition,
                wind_kph_x10,
                gust_kph_x10,
                rain_probability_bp,
                rain_mm_x10,
                temp_min_c_x10,
                temp_max_c_x10,
                lightning_km_x10,
                aqi,
                clean_text(summary, "summary", max_length=1000, allow_empty=True),
                clean_text(actor, "recorded_by", max_length=120),
            ),
        )
        forecast_id = int(cursor.lastrowid or 0)
        superseded_id = None
        if previous is not None:
            superseded_id = int(previous["id"])
            conn.execute(
                "UPDATE weather_forecasts SET status = 'superseded',"
                " superseded_by_id = ? WHERE id = ?",
                (forecast_id, superseded_id),
            )
        audit.record(
            conn,
            actor,
            "weather.forecast_record",
            "weather_forecast",
            forecast_id,
            {"source": source["code"], "superseded_id": superseded_id},
        )
    view = _forecast_view(conn, forecast_id)
    view["superseded_id"] = superseded_id
    return view


def list_forecasts(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    source_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List forecast snapshots, newest valid window first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if source_code is not None:
        clauses.append("source_id = ?")
        params.append(get_source(conn, source_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("current", "superseded"), "status"))
    return _list(
        conn,
        "weather_forecasts",
        clauses,
        params,
        "valid_from DESC, issued_at DESC, id DESC",
        lambda i: _forecast_view(conn, i),
    )


# --------------------------------------------------------------- observations


def _observation_view(conn: sqlite3.Connection, observation_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, s.code AS source_code, v.code AS venue_code"
        " FROM weather_observations o"
        " JOIN weather_sources s ON s.id = o.source_id"
        " JOIN venues v ON v.id = o.venue_id WHERE o.id = ?",
        (observation_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"observation #{observation_id} does not exist", code="observation_not_found"
        )
    return view


def record_observation(
    conn: sqlite3.Connection,
    actor: str,
    *,
    source_code: str,
    observed_at: str,
    condition: str = "cloudy",
    wind_kph_x10: int = 0,
    gust_kph_x10: int = 0,
    rain_mm_x10: int = 0,
    temp_c_x10: int = 200,
    lightning_km_x10: int | None = None,
    aqi: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Record a point observation.

    Lightning inside a live performance's radius automatically opens a
    hold on that performance (doors minus two hours through the final
    curtain) -- the house does not wait for someone to remember.
    """
    _choice(condition, CONDITIONS, "condition")
    _readings(
        wind_kph_x10=wind_kph_x10,
        gust_kph_x10=gust_kph_x10,
        rain_mm_x10=rain_mm_x10,
        lightning_km_x10=lightning_km_x10,
        aqi=aqi,
    )
    _scaled(temp_c_x10, "temp_c_x10", -600, 600)
    with mutate(conn):
        source = _require_source(conn, source_code, OBSERVATION_SOURCES, "observations")
        moment = parse_datetime(observed_at, "observed_at")
        holds_started: list[int] = []
        duplicate = conn.execute(
            "SELECT id FROM weather_observations WHERE source_id = ? AND observed_at = ?",
            (source["id"], format_datetime(moment)),
        ).fetchone()
        if duplicate is not None:
            raise ConflictError(
                f"{source['code']} already has an observation at {format_datetime(moment)}",
                code="observation_exists",
            )
        cursor = conn.execute(
            "INSERT INTO weather_observations (source_id, venue_id, observed_at,"
            " condition, wind_kph_x10, gust_kph_x10, rain_mm_x10, temp_c_x10,"
            " lightning_km_x10, aqi, note, recorded_by)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                source["id"],
                source["venue_id"],
                format_datetime(moment),
                condition,
                wind_kph_x10,
                gust_kph_x10,
                rain_mm_x10,
                temp_c_x10,
                lightning_km_x10,
                aqi,
                clean_text(note, "note", max_length=1000, allow_empty=True),
                clean_text(actor, "recorded_by", max_length=120),
            ),
        )
        observation_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "weather.observation_record",
            "weather_observation",
            observation_id,
            {"source": source["code"], "lightning_km_x10": lightning_km_x10},
        )
        if lightning_km_x10 is not None:
            holds_started = _auto_lightning_holds(
                conn, actor, int(source["venue_id"]), moment, lightning_km_x10
            )
    view = _observation_view(conn, observation_id)
    view["holds_started"] = holds_started
    return view


def _auto_lightning_holds(
    conn: sqlite3.Connection,
    actor: str,
    venue_id: int,
    moment: datetime,
    lightning_km_x10: int,
) -> list[int]:
    """Open holds on live performances whose lightning radius is breached."""
    rows = conn.execute(
        "SELECT pf.id FROM performances pf JOIN stages st ON st.id = pf.stage_id"
        " WHERE st.venue_id = ? AND pf.status IN ('scheduled', 'on_sale')"
        " AND pf.starts_at <= ? ORDER BY pf.starts_at",
        (venue_id, format_datetime(moment + timedelta(hours=2))),
    ).fetchall()
    started: list[int] = []
    for row in rows:
        performance = _performance(conn, int(row["id"]))
        ends = parse_datetime(str(performance["ends_at"]))
        if moment >= ends:
            continue
        limits = _effective_limits(conn, performance)
        if lightning_km_x10 > int(limits["lightning_radius_km_x10"]):
            continue
        existing = conn.execute(
            "SELECT id FROM weather_holds WHERE performance_id = ? AND status = 'active'",
            (performance["id"],),
        ).fetchone()
        if existing is not None:
            continue
        cursor = conn.execute(
            "INSERT INTO weather_holds (performance_id, started_at, kind, detail,"
            " started_by, automatic) VALUES (?, ?, 'lightning', ?, ?, 1)",
            (
                performance["id"],
                format_datetime(moment),
                f"lightning {_fmt_x10(lightning_km_x10, 'km')} away, inside the"
                f" {_fmt_x10(int(limits['lightning_radius_km_x10']), 'km')} radius",
                clean_text(actor, "started_by", max_length=120),
            ),
        )
        hold_id = int(cursor.lastrowid or 0)
        started.append(hold_id)
        audit.record(
            conn,
            actor,
            "weather.hold_start",
            "weather_hold",
            hold_id,
            {"performance_id": performance["id"], "automatic": True},
        )
    return started


def list_observations(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    source_code: str | None = None,
) -> list[dict[str, Any]]:
    """List observations, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if source_code is not None:
        clauses.append("source_id = ?")
        params.append(get_source(conn, source_code)["id"])
    return _list(
        conn,
        "weather_observations",
        clauses,
        params,
        "observed_at DESC, id DESC",
        lambda i: _observation_view(conn, i),
    )


# --------------------------------------------------------------------- limits


def default_limits(stage_type: str) -> dict[str, int]:
    """Default weather limits for a stage type."""
    _choice(stage_type, venues.STAGE_TYPES, "stage_type")
    return dict(STAGE_DEFAULTS[stage_type])


def _limits_view(conn: sqlite3.Connection, limits_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, st.code AS stage_code, v.code AS venue_code,"
        " pr.code AS production_code FROM weather_limits l"
        " LEFT JOIN stages st ON st.id = l.stage_id"
        " LEFT JOIN venues v ON v.id = st.venue_id"
        " LEFT JOIN productions pr ON pr.id = l.production_id WHERE l.id = ?",
        (limits_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"limits #{limits_id} do not exist", code="limits_not_found")
    if view["stage_id"] is not None and view["production_id"] is not None:
        view["scope"] = "production_stage"
    elif view["production_id"] is not None:
        view["scope"] = "production"
    else:
        view["scope"] = "stage"
    return view


def _validate_limits(values: dict[str, int]) -> None:
    _scaled(values["max_wind_kph_x10"], "max_wind_kph_x10", 1, 2000)
    _scaled(values["max_gust_kph_x10"], "max_gust_kph_x10", 1, 3000)
    if values["max_gust_kph_x10"] < values["max_wind_kph_x10"]:
        raise ValidationError("max gust must be at least max wind", code="gust_below_wind")
    _scaled(values["max_rain_probability_bp"], "max_rain_probability_bp", 0, 10_000)
    _scaled(values["max_rain_mm_x10"], "max_rain_mm_x10", 0, 2000)
    _scaled(values["lightning_radius_km_x10"], "lightning_radius_km_x10", 1, 1000)
    _scaled(values["min_temp_c_x10"], "min_temp_c_x10", -600, 600)
    _scaled(values["max_temp_c_x10"], "max_temp_c_x10", -600, 600)
    if values["max_temp_c_x10"] <= values["min_temp_c_x10"]:
        raise ValidationError("max temp must exceed min temp", code="bad_temp_range")
    _scaled(values["max_aqi"], "max_aqi", 1, 1000)
    _scaled(values["amber_fraction_bp"], "amber_fraction_bp", 1000, 10_000)
    _scaled(values["clear_period_minutes"], "clear_period_minutes", 5, 240)


def _resolve_limit_target(
    conn: sqlite3.Connection,
    venue_code: str | None,
    stage_code: str | None,
    production_code: str | None,
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    stage = None
    production = None
    if stage_code is not None:
        if not venue_code:
            raise ValidationError("a stage limit needs its venue", code="venue_required")
        stage = venues.get_stage(conn, venue_code, stage_code)
    elif venue_code is not None:
        raise ValidationError("a venue alone is not a limit target", code="stage_required")
    if production_code is not None:
        production = productions.get_production(conn, production_code)
    if stage is None and production is None:
        raise ValidationError(
            "set limits for a stage, a production, or both", code="target_required"
        )
    return stage, production


def _find_limits(
    conn: sqlite3.Connection, stage_id: int | None, production_id: int | None
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM weather_limits WHERE stage_id IS ? AND production_id IS ?",
        (stage_id, production_id),
    ).fetchone()
    return row_dict(row)


def set_limits(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str | None = None,
    stage_code: str | None = None,
    production_code: str | None = None,
    notes: str = "",
    **overrides: int | None,
) -> dict[str, Any]:
    """Create or update weather limits for a stage/production scope.

    Unset fields start from the stage-type defaults (or the outdoor
    defaults for a production-only scope) and, on update, from the
    row already on record -- so a caller can tighten one number
    without restating the whole policy.
    """
    unknown = set(overrides) - set(LIMIT_FIELDS)
    if unknown:
        raise ValidationError(
            f"unknown limit field(s): {', '.join(sorted(unknown))}", code="bad_field"
        )
    with mutate(conn):
        stage, production = _resolve_limit_target(conn, venue_code, stage_code, production_code)
        stage_id = int(stage["id"]) if stage else None
        production_id = int(production["id"]) if production else None
        existing = _find_limits(conn, stage_id, production_id)
        if existing is not None:
            values = {field: int(existing[field]) for field in LIMIT_FIELDS}
        elif stage is not None:
            values = default_limits(str(stage["stage_type"]))
        else:
            values = default_limits("outdoor")
        for field, value in overrides.items():
            if value is not None:
                values[field] = value
        _validate_limits(values)
        columns = records.column_list(LIMIT_FIELDS, frozenset(LIMIT_FIELDS))
        if existing is not None:
            assignments = records.assignments_sql(LIMIT_FIELDS, frozenset(LIMIT_FIELDS))
            conn.execute(
                f"UPDATE weather_limits SET {assignments}, notes = ? WHERE id = ?",
                (
                    *[values[field] for field in LIMIT_FIELDS],
                    clean_text(notes, "notes", max_length=1000, allow_empty=True)
                    if notes
                    else existing["notes"],
                    existing["id"],
                ),
            )
            limits_id = int(existing["id"])
        else:
            placeholders = ", ".join("?" for _ in LIMIT_FIELDS)
            cursor = conn.execute(
                f"INSERT INTO weather_limits (stage_id, production_id, {columns}, notes)"
                f" VALUES (?, ?, {placeholders}, ?)",
                (
                    stage_id,
                    production_id,
                    *[values[field] for field in LIMIT_FIELDS],
                    clean_text(notes, "notes", max_length=1000, allow_empty=True),
                ),
            )
            limits_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "weather.limits_set",
            "weather_limits",
            limits_id,
            {
                "stage": stage["code"] if stage else None,
                "production": production["code"] if production else None,
            },
        )
    return _limits_view(conn, limits_id)


def clear_limits(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str | None = None,
    stage_code: str | None = None,
    production_code: str | None = None,
) -> dict[str, Any]:
    """Remove a limits row, falling back to the next scope/defaults."""
    with mutate(conn):
        stage, production = _resolve_limit_target(conn, venue_code, stage_code, production_code)
        existing = _find_limits(
            conn,
            int(stage["id"]) if stage else None,
            int(production["id"]) if production else None,
        )
        if existing is None:
            raise NotFoundError("no limits are set for that scope", code="limits_not_found")
        view = _limits_view(conn, int(existing["id"]))
        conn.execute("DELETE FROM weather_limits WHERE id = ?", (existing["id"],))
        audit.record(conn, actor, "weather.limits_clear", "weather_limits", int(existing["id"]), {})
    view["cleared"] = True
    return view


def list_limits(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List every explicit limits row."""
    return _list(conn, "weather_limits", [], [], "id", lambda i: _limits_view(conn, i))


def _effective_limits(conn: sqlite3.Connection, performance: dict[str, Any]) -> dict[str, Any]:
    """Most specific limits for a performance, with their provenance."""
    stage_id = int(performance["stage_id"])
    production_id = int(performance["production_id"])
    for scope, found in (
        ("production_stage", _find_limits(conn, stage_id, production_id)),
        ("production", _find_limits(conn, None, production_id)),
        ("stage", _find_limits(conn, stage_id, None)),
    ):
        if found is not None:
            result: dict[str, Any] = {field: int(found[field]) for field in LIMIT_FIELDS}
            result["scope"] = scope
            result["limits_id"] = int(found["id"])
            return result
    defaults: dict[str, Any] = dict(default_limits(str(performance["stage_type"])))
    defaults["scope"] = f"default:{performance['stage_type']}"
    defaults["limits_id"] = None
    return defaults


def limits_for_performance(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Effective weather limits for one performance."""
    performance = _performance(conn, performance_id)
    result = _effective_limits(conn, performance)
    result["performance_id"] = performance_id
    result["production_code"] = performance["production_code"]
    result["stage_code"] = performance["stage_code"]
    result["venue_code"] = performance["venue_code"]
    result["stage_type"] = performance["stage_type"]
    return result


# ----------------------------------------------------------------- assessment


def _reason(level: str, code: str, message: str) -> dict[str, str]:
    return {"level": level, "code": code, "message": message}


def _upper_reason(
    reasons: list[dict[str, str]],
    *,
    label: str,
    code: str,
    value: int,
    limit: int,
    shown_value: str,
    shown_limit: str,
    amber_bp: int,
) -> None:
    if value > limit:
        reasons.append(
            _reason("red", code, f"{label} {shown_value} exceeds the {shown_limit} limit")
        )
    elif limit > 0 and value * 10_000 >= limit * amber_bp and value > 0:
        reasons.append(
            _reason("amber", code, f"{label} {shown_value} is near the {shown_limit} limit")
        )


def _evaluate(
    label: str,
    *,
    condition: str,
    wind_kph_x10: int,
    gust_kph_x10: int,
    rain_mm_x10: int,
    rain_probability_bp: int | None,
    temp_low_c_x10: int,
    temp_high_c_x10: int,
    lightning_km_x10: int | None,
    aqi: int | None,
    limits: dict[str, Any],
    reasons: list[dict[str, str]],
) -> bool:
    """Compare one reading set with the limits; return lightning breach."""
    amber_bp = int(limits["amber_fraction_bp"])
    _upper_reason(
        reasons,
        label=f"{label} wind",
        code="wind",
        value=wind_kph_x10,
        limit=int(limits["max_wind_kph_x10"]),
        shown_value=_fmt_x10(wind_kph_x10, "km/h"),
        shown_limit=_fmt_x10(int(limits["max_wind_kph_x10"]), "km/h"),
        amber_bp=amber_bp,
    )
    _upper_reason(
        reasons,
        label=f"{label} gusts",
        code="gust",
        value=gust_kph_x10,
        limit=int(limits["max_gust_kph_x10"]),
        shown_value=_fmt_x10(gust_kph_x10, "km/h"),
        shown_limit=_fmt_x10(int(limits["max_gust_kph_x10"]), "km/h"),
        amber_bp=amber_bp,
    )
    if rain_probability_bp is not None:
        _upper_reason(
            reasons,
            label=f"{label} rain probability",
            code="rain_probability",
            value=rain_probability_bp,
            limit=int(limits["max_rain_probability_bp"]),
            shown_value=f"{rain_probability_bp // 100}.{rain_probability_bp % 100:02d}%",
            shown_limit=(
                f"{int(limits['max_rain_probability_bp']) // 100}."
                f"{int(limits['max_rain_probability_bp']) % 100:02d}%"
            ),
            amber_bp=amber_bp,
        )
    _upper_reason(
        reasons,
        label=f"{label} rain",
        code="rain_amount",
        value=rain_mm_x10,
        limit=int(limits["max_rain_mm_x10"]),
        shown_value=_fmt_x10(rain_mm_x10, "mm"),
        shown_limit=_fmt_x10(int(limits["max_rain_mm_x10"]), "mm"),
        amber_bp=amber_bp,
    )
    if temp_low_c_x10 < int(limits["min_temp_c_x10"]):
        reasons.append(
            _reason(
                "red",
                "temp_low",
                f"{label} temperature {_fmt_x10(temp_low_c_x10, 'C')} is below the"
                f" {_fmt_x10(int(limits['min_temp_c_x10']), 'C')} minimum",
            )
        )
    elif temp_low_c_x10 <= int(limits["min_temp_c_x10"]) + 20:
        reasons.append(
            _reason(
                "amber",
                "temp_low",
                f"{label} temperature {_fmt_x10(temp_low_c_x10, 'C')} is near the"
                f" {_fmt_x10(int(limits['min_temp_c_x10']), 'C')} minimum",
            )
        )
    if temp_high_c_x10 > int(limits["max_temp_c_x10"]):
        reasons.append(
            _reason(
                "red",
                "temp_high",
                f"{label} temperature {_fmt_x10(temp_high_c_x10, 'C')} exceeds the"
                f" {_fmt_x10(int(limits['max_temp_c_x10']), 'C')} maximum",
            )
        )
    elif temp_high_c_x10 >= int(limits["max_temp_c_x10"]) - 20:
        reasons.append(
            _reason(
                "amber",
                "temp_high",
                f"{label} temperature {_fmt_x10(temp_high_c_x10, 'C')} is near the"
                f" {_fmt_x10(int(limits['max_temp_c_x10']), 'C')} maximum",
            )
        )
    if aqi is not None:
        _upper_reason(
            reasons,
            label=f"{label} air quality index",
            code="aqi",
            value=aqi,
            limit=int(limits["max_aqi"]),
            shown_value=str(aqi),
            shown_limit=str(limits["max_aqi"]),
            amber_bp=amber_bp,
        )
    if condition in ("storm", "snow", "fog", "heat"):
        reasons.append(_reason("amber", "condition", f"{label} condition is {condition}"))
    if lightning_km_x10 is None:
        return False
    radius = int(limits["lightning_radius_km_x10"])
    if lightning_km_x10 <= radius:
        reasons.append(
            _reason(
                "red",
                "lightning",
                f"{label} lightning {_fmt_x10(lightning_km_x10, 'km')} away is inside"
                f" the {_fmt_x10(radius, 'km')} radius",
            )
        )
        return True
    if lightning_km_x10 * 2 <= radius * 3:
        reasons.append(
            _reason(
                "amber",
                "lightning",
                f"{label} lightning {_fmt_x10(lightning_km_x10, 'km')} away is"
                f" approaching the {_fmt_x10(radius, 'km')} radius",
            )
        )
    return False


def _latest_forecast(
    conn: sqlite3.Connection, venue_id: int, starts: datetime, ends: datetime, at: datetime
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM weather_forecasts WHERE venue_id = ? AND status = 'current'"
        " AND valid_from < ? AND valid_to > ? AND issued_at <= ?"
        " ORDER BY issued_at DESC, id DESC LIMIT 1",
        (venue_id, format_datetime(ends), format_datetime(starts), format_datetime(at)),
    ).fetchone()
    return row_dict(row)


def _latest_observation(
    conn: sqlite3.Connection, venue_id: int, at: datetime
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM weather_observations WHERE venue_id = ? AND observed_at <= ?"
        " ORDER BY observed_at DESC, id DESC LIMIT 1",
        (venue_id, format_datetime(at)),
    ).fetchone()
    return row_dict(row)


def _assess(conn: sqlite3.Connection, performance: dict[str, Any], at: datetime) -> dict[str, Any]:
    """Compute (but do not store) the risk assessment for a performance."""
    if performance["status"] in ("performed", "cancelled"):
        raise StateError(
            f"performance #{performance['id']} is {performance['status']}",
            code="performance_final",
        )
    limits = _effective_limits(conn, performance)
    starts = parse_datetime(str(performance["starts_at"]))
    ends = parse_datetime(str(performance["ends_at"]))
    venue_id = int(performance["venue_id"])
    forecast = _latest_forecast(conn, venue_id, starts, ends, at)
    observation = _latest_observation(conn, venue_id, at)
    reasons: list[dict[str, str]] = []
    lightning = False
    fresh_observation = False
    if observation is not None:
        age = at - parse_datetime(str(observation["observed_at"]))
        fresh_observation = age <= timedelta(minutes=OBSERVATION_FRESH_MINUTES)
    if forecast is not None:
        issued = parse_datetime(str(forecast["issued_at"]))
        if at - issued > timedelta(hours=FORECAST_STALE_HOURS):
            reasons.append(
                _reason(
                    "amber",
                    "forecast_stale",
                    f"latest forecast was issued {forecast['issued_at']}, over"
                    f" {FORECAST_STALE_HOURS}h ago",
                )
            )
        lightning = (
            _evaluate(
                "forecast",
                condition=str(forecast["condition"]),
                wind_kph_x10=int(forecast["wind_kph_x10"]),
                gust_kph_x10=int(forecast["gust_kph_x10"]),
                rain_mm_x10=int(forecast["rain_mm_x10"]),
                rain_probability_bp=int(forecast["rain_probability_bp"]),
                temp_low_c_x10=int(forecast["temp_min_c_x10"]),
                temp_high_c_x10=int(forecast["temp_max_c_x10"]),
                lightning_km_x10=forecast["lightning_km_x10"],
                aqi=forecast["aqi"],
                limits=limits,
                reasons=reasons,
            )
            or lightning
        )
    if observation is not None and fresh_observation:
        lightning = (
            _evaluate(
                "observed",
                condition=str(observation["condition"]),
                wind_kph_x10=int(observation["wind_kph_x10"]),
                gust_kph_x10=int(observation["gust_kph_x10"]),
                rain_mm_x10=int(observation["rain_mm_x10"]),
                rain_probability_bp=None,
                temp_low_c_x10=int(observation["temp_c_x10"]),
                temp_high_c_x10=int(observation["temp_c_x10"]),
                lightning_km_x10=observation["lightning_km_x10"],
                aqi=observation["aqi"],
                limits=limits,
                reasons=reasons,
            )
            or lightning
        )
    elif starts - at <= timedelta(minutes=OBSERVATION_FRESH_MINUTES):
        # Curtain is near (or past) and nobody is watching the sky.
        if observation is None:
            reasons.append(
                _reason("amber", "no_observation", "no observation on record at the venue")
            )
        else:
            reasons.append(
                _reason(
                    "amber",
                    "observation_stale",
                    f"latest observation is from {observation['observed_at']}, over"
                    f" {OBSERVATION_FRESH_MINUTES // 60}h old",
                )
            )
    if forecast is None and not fresh_observation:
        reasons.append(
            _reason(
                "amber",
                "no_forecast",
                "no current forecast covers the performance window",
            )
        )
    hold = conn.execute(
        "SELECT * FROM weather_holds WHERE performance_id = ? AND status = 'active'",
        (performance["id"],),
    ).fetchone()
    if hold is not None:
        reasons.append(
            _reason(
                "red",
                "active_hold",
                f"weather hold #{hold['id']} ({hold['kind']}) is active since"
                f" {hold['started_at']}",
            )
        )
        if hold["kind"] == "lightning":
            lightning = True
    level = "green"
    for reason in reasons:
        if LEVEL_RANK[reason["level"]] > LEVEL_RANK[level]:
            level = reason["level"]
    if level == "green" and not reasons:
        reasons.append(_reason("green", "within_limits", "all readings inside the limits"))
    return {
        "performance_id": int(performance["id"]),
        "production_code": performance["production_code"],
        "venue_code": performance["venue_code"],
        "stage_code": performance["stage_code"],
        "stage_type": performance["stage_type"],
        "starts_at": performance["starts_at"],
        "ends_at": performance["ends_at"],
        "assessed_at": format_datetime(at),
        "level": level,
        "reasons": reasons,
        "limits": limits,
        "forecast_id": int(forecast["id"]) if forecast else None,
        "observation_id": int(observation["id"]) if observation and fresh_observation else None,
        "lightning_within_radius": lightning,
        "active_hold_id": int(hold["id"]) if hold else None,
    }


def preview_assessment(conn: sqlite3.Connection, performance_id: int, *, at: str) -> dict[str, Any]:
    """Assess a performance without recording anything."""
    performance = _performance(conn, performance_id)
    return _assess(conn, performance, parse_datetime(at, "at"))


def _assessment_view(conn: sqlite3.Connection, assessment_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, pr.code AS production_code, st.code AS stage_code,"
        " v.code AS venue_code, pf.starts_at FROM weather_assessments a"
        " JOIN performances pf ON pf.id = a.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id WHERE a.id = ?",
        (assessment_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(
            f"assessment #{assessment_id} does not exist", code="assessment_not_found"
        )
    view["reasons"] = json.loads(str(view["reasons"]))
    view["limits"] = json.loads(str(view.pop("limits_snapshot")))
    view["lightning_within_radius"] = bool(view["lightning_within_radius"])
    return view


def _store_assessment(conn: sqlite3.Connection, actor: str, assessment: dict[str, Any]) -> int:
    cursor = conn.execute(
        "INSERT INTO weather_assessments (performance_id, forecast_id,"
        " observation_id, assessed_at, assessed_by, level, reasons,"
        " limits_snapshot, lightning_within_radius)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            assessment["performance_id"],
            assessment["forecast_id"],
            assessment["observation_id"],
            assessment["assessed_at"],
            clean_text(actor, "assessed_by", max_length=120),
            assessment["level"],
            json.dumps(assessment["reasons"], sort_keys=True),
            json.dumps(assessment["limits"], sort_keys=True),
            1 if assessment["lightning_within_radius"] else 0,
        ),
    )
    assessment_id = int(cursor.lastrowid or 0)
    audit.record(
        conn,
        actor,
        "weather.assess",
        "weather_assessment",
        assessment_id,
        {"performance_id": assessment["performance_id"], "level": assessment["level"]},
    )
    return assessment_id


def record_assessment(
    conn: sqlite3.Connection, actor: str, performance_id: int, *, at: str
) -> dict[str, Any]:
    """Assess a performance and store the verdict with its reasons."""
    with mutate(conn):
        performance = _performance(conn, performance_id)
        assessment = _assess(conn, performance, parse_datetime(at, "at"))
        assessment_id = _store_assessment(conn, actor, assessment)
    return _assessment_view(conn, assessment_id)


def list_assessments(
    conn: sqlite3.Connection, *, performance_id: int | None = None
) -> list[dict[str, Any]]:
    """List stored assessments, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    return _list(
        conn,
        "weather_assessments",
        clauses,
        params,
        "assessed_at DESC, id DESC",
        lambda i: _assessment_view(conn, i),
    )


# ------------------------------------------------------------- refund exposure


def refund_exposure(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """What cancelling now would refund: sold tickets plus booking fees.

    Mirrors the box-office cancellation rule (the house cancelled, so
    the fee comes back too), computed read-only so a decision can be
    priced before it is taken.
    """
    performance = _performance(conn, performance_id)
    sold = conn.execute(
        "SELECT COUNT(*) AS tickets,"
        " COALESCE(SUM(price_cents - discount_cents), 0) AS paid_cents"
        " FROM tickets WHERE performance_id = ? AND status = 'sold'",
        (performance_id,),
    ).fetchone()
    held = conn.execute(
        "SELECT COUNT(*) AS n FROM tickets WHERE performance_id = ? AND status = 'held'",
        (performance_id,),
    ).fetchone()["n"]
    orders = conn.execute(
        "SELECT COUNT(DISTINCT o.id) AS orders,"
        " COALESCE(SUM(o.fee_cents), 0) AS fee_cents"
        " FROM orders o WHERE o.performance_id = ?"
        " AND o.status IN ('completed', 'partially_refunded')"
        " AND EXISTS (SELECT 1 FROM tickets t WHERE t.order_id = o.id"
        "             AND t.status = 'sold')",
        (performance_id,),
    ).fetchone()
    buyers = conn.execute(
        "SELECT COUNT(DISTINCT CASE WHEN o.buyer_email <> ''"
        " THEN lower(o.buyer_email) ELSE lower(o.buyer_name) END) AS n"
        " FROM orders o WHERE o.performance_id = ?"
        " AND EXISTS (SELECT 1 FROM tickets t WHERE t.order_id = o.id"
        "             AND t.status = 'sold')",
        (performance_id,),
    ).fetchone()["n"]
    already = conn.execute(
        "SELECT COALESCE(SUM(refunded_cents), 0) AS n FROM tickets" " WHERE performance_id = ?",
        (performance_id,),
    ).fetchone()["n"]
    paid = int(sold["paid_cents"])
    fees = int(orders["fee_cents"])
    return {
        "performance_id": performance_id,
        "production_code": performance["production_code"],
        "starts_at": performance["starts_at"],
        "status": performance["status"],
        "sold_tickets": int(sold["tickets"]),
        "held_tickets": int(held),
        "orders": int(orders["orders"]),
        "buyers": int(buyers),
        "paid_cents": paid,
        "fee_cents": fees,
        "exposure_cents": paid + fees,
        "already_refunded_cents": int(already),
    }


# ---------------------------------------------------------------------- holds


def _hold_view(conn: sqlite3.Connection, hold_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, pr.code AS production_code, pf.starts_at"
        " FROM weather_holds h"
        " JOIN performances pf ON pf.id = h.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id WHERE h.id = ?",
        (hold_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"hold #{hold_id} does not exist", code="hold_not_found")
    view["automatic"] = bool(view["automatic"])
    if view["cleared_at"]:
        view["duration_minutes"] = int(
            (
                parse_datetime(str(view["cleared_at"])) - parse_datetime(str(view["started_at"]))
            ).total_seconds()
            // 60
        )
    else:
        view["duration_minutes"] = None
    return view


def active_hold(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any] | None:
    """The performance's active weather hold, if any."""
    row = conn.execute(
        "SELECT id FROM weather_holds WHERE performance_id = ? AND status = 'active'",
        (performance_id,),
    ).fetchone()
    return _hold_view(conn, int(row["id"])) if row else None


def start_hold(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    started_at: str,
    kind: str = "lightning",
    detail: str,
) -> dict[str, Any]:
    """Put a live performance on a weather hold."""
    _choice(kind, HOLD_KINDS, "kind")
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']} and cannot be held",
                code="performance_not_live",
            )
        moment = parse_datetime(started_at, "started_at")
        if active_hold(conn, performance_id) is not None:
            raise ConflictError(
                f"performance #{performance_id} is already on hold", code="hold_active"
            )
        cursor = conn.execute(
            "INSERT INTO weather_holds (performance_id, started_at, kind, detail,"
            " started_by) VALUES (?, ?, ?, ?, ?)",
            (
                performance_id,
                format_datetime(moment),
                kind,
                clean_text(detail, "detail", max_length=1000),
                clean_text(actor, "started_by", max_length=120),
            ),
        )
        hold_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "weather.hold_start",
            "weather_hold",
            hold_id,
            {"performance_id": performance_id, "kind": kind, "automatic": False},
        )
    return _hold_view(conn, hold_id)


def clear_hold(
    conn: sqlite3.Connection,
    actor: str,
    hold_id: int,
    *,
    cleared_at: str,
    note: str,
) -> dict[str, Any]:
    """All-clear a hold, on evidence for lightning holds.

    A lightning hold clears only when the clear period has elapsed
    since the last within-radius observation at the venue *and* a
    later observation confirms lightning beyond the radius (or none
    detected). Other holds clear on the note alone.
    """
    with mutate(conn):
        hold = _hold_view(conn, hold_id)
        if hold["status"] != "active":
            raise StateError(f"hold #{hold_id} is already cleared", code="hold_cleared")
        moment = parse_datetime(cleared_at, "cleared_at")
        if moment < parse_datetime(str(hold["started_at"])):
            raise ValidationError("cleared_at precedes the hold start", code="bad_time")
        performance = _performance(conn, int(hold["performance_id"]))
        if hold["kind"] == "lightning":
            limits = _effective_limits(conn, performance)
            radius = int(limits["lightning_radius_km_x10"])
            clear_minutes = int(limits["clear_period_minutes"])
            strikes = conn.execute(
                "SELECT MAX(observed_at) AS last_at FROM weather_observations"
                " WHERE venue_id = ? AND lightning_km_x10 IS NOT NULL"
                " AND lightning_km_x10 <= ? AND observed_at <= ?",
                (performance["venue_id"], radius, format_datetime(moment)),
            ).fetchone()["last_at"]
            last_strike = (
                parse_datetime(str(strikes)) if strikes else parse_datetime(str(hold["started_at"]))
            )
            earliest = last_strike + timedelta(minutes=clear_minutes)
            if moment < earliest:
                raise StateError(
                    f"lightning was inside the {_fmt_x10(radius, 'km')} radius at"
                    f" {format_datetime(last_strike)}; the {clear_minutes}-minute clear"
                    f" period runs until {format_datetime(earliest)}",
                    code="clear_period",
                )
            confirming = conn.execute(
                "SELECT id FROM weather_observations WHERE venue_id = ?"
                " AND observed_at > ? AND observed_at <= ?"
                " AND (lightning_km_x10 IS NULL OR lightning_km_x10 > ?)"
                " ORDER BY observed_at DESC LIMIT 1",
                (
                    performance["venue_id"],
                    format_datetime(last_strike),
                    format_datetime(moment),
                    radius,
                ),
            ).fetchone()
            if confirming is None:
                raise StateError(
                    "no observation after the last within-radius lightning confirms"
                    " it has moved beyond the radius",
                    code="no_all_clear_evidence",
                )
        conn.execute(
            "UPDATE weather_holds SET status = 'cleared', cleared_at = ?,"
            " cleared_by = ?, clear_note = ? WHERE id = ?",
            (
                format_datetime(moment),
                clean_text(actor, "cleared_by", max_length=120),
                clean_text(note, "note", max_length=1000),
                hold_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "weather.hold_clear",
            "weather_hold",
            hold_id,
            {"performance_id": hold["performance_id"]},
        )
    return _hold_view(conn, hold_id)


def list_holds(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List weather holds, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "cleared"), "status"))
    return _list(
        conn,
        "weather_holds",
        clauses,
        params,
        "started_at DESC, id DESC",
        lambda i: _hold_view(conn, i),
    )


# ------------------------------------------------------------------ decisions


def _check_stage_window(
    conn: sqlite3.Connection,
    performance: dict[str, Any],
    *,
    stage_id: int,
    stage_code: str,
    start: datetime,
    end: datetime,
) -> None:
    """Refuse a window that collides on the target stage."""
    rows = conn.execute(
        "SELECT pf.id, pf.starts_at, pr.code AS production_code,"
        " pr.runtime_minutes, pr.intervals FROM performances pf"
        " JOIN productions pr ON pr.id = pf.production_id"
        " WHERE pf.stage_id = ? AND pf.id != ?"
        " AND pf.status NOT IN ('cancelled', 'postponed') AND pf.starts_at < ?"
        " AND pf.starts_at > ?",
        (
            stage_id,
            performance["id"],
            format_datetime(end),
            format_datetime(start - timedelta(days=2)),
        ),
    ).fetchall()
    for other in rows:
        other_start = parse_datetime(str(other["starts_at"]))
        other_end = other_start + timedelta(minutes=boxoffice.performance_minutes(dict(other)))
        if start < other_end and other_start < end:
            raise ConflictError(
                f"stage {stage_code} already hosts {other['production_code']}"
                f" performance #{other['id']} at {other['starts_at']}",
                code="stage_double_booked",
            )
    rehearsal = conn.execute(
        "SELECT h.id, h.starts_at, h.ends_at, pr.code AS production_code"
        " FROM rehearsals h JOIN productions pr ON pr.id = h.production_id"
        " WHERE h.stage_id = ? AND h.status != 'cancelled'"
        " AND h.starts_at < ? AND h.ends_at > ? ORDER BY h.starts_at LIMIT 1",
        (stage_id, format_datetime(end), format_datetime(start)),
    ).fetchone()
    if rehearsal is not None:
        raise ConflictError(
            f"stage {stage_code} has {rehearsal['production_code']} rehearsal"
            f" #{rehearsal['id']} ({rehearsal['starts_at']} to {rehearsal['ends_at']})",
            code="stage_double_booked",
        )
    diary.check_stage_free(
        conn,
        stage_id=stage_id,
        stage_code=stage_code,
        production_id=int(performance["production_id"]),
        start=start,
        end=end,
    )


def _decision_view(conn: sqlite3.Connection, decision_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, pr.code AS production_code, pf.starts_at,"
        " st.code AS target_stage_code, v.code AS target_venue_code,"
        " a.level AS assessment_level FROM weather_decisions d"
        " JOIN performances pf ON pf.id = d.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " LEFT JOIN stages st ON st.id = d.target_stage_id"
        " LEFT JOIN venues v ON v.id = st.venue_id"
        " LEFT JOIN weather_assessments a ON a.id = d.assessment_id"
        " WHERE d.id = ?",
        (decision_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"decision #{decision_id} does not exist", code="decision_not_found")
    view["tasks"] = [
        _task_view(conn, int(task["id"]))
        for task in conn.execute(
            "SELECT id FROM weather_comm_tasks WHERE decision_id = ? ORDER BY due_at, channel",
            (decision_id,),
        ).fetchall()
    ]
    return view


def _task_view(conn: sqlite3.Connection, task_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, pr.code AS production_code, d.decision FROM weather_comm_tasks t"
        " JOIN performances prf ON prf.id = t.performance_id"
        " JOIN productions pr ON pr.id = prf.production_id"
        " JOIN weather_decisions d ON d.id = t.decision_id WHERE t.id = ?",
        (task_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"task #{task_id} does not exist", code="task_not_found")
    return view


def _raise_tasks(
    conn: sqlite3.Connection,
    *,
    decision_id: int,
    performance: dict[str, Any],
    decision: str,
    decided: datetime,
    channels: tuple[str, ...],
    audience: int,
    message: str,
) -> list[int]:
    due = decided + timedelta(minutes=DECISION_DUE_MINUTES[decision])
    task_ids: list[int] = []
    for channel in channels:
        cursor = conn.execute(
            "INSERT INTO weather_comm_tasks (decision_id, performance_id, channel,"
            " due_at, message, audience_count) VALUES (?, ?, ?, ?, ?, ?)",
            (
                decision_id,
                performance["id"],
                channel,
                format_datetime(due),
                message,
                audience,
            ),
        )
        task_ids.append(int(cursor.lastrowid or 0))
    return task_ids


def _decision_message(decision: str, performance: dict[str, Any], extra: str) -> str:
    base = (
        f"{performance['production_code']} performance #{performance['id']}"
        f" at {performance['starts_at']}"
    )
    wording = {
        "proceed": f"{base} goes ahead as scheduled.",
        "delay": f"{base} is delayed{extra}.",
        "interval_extension": f"{base}: the interval is extended{extra}.",
        "postpone": f"{base} is postponed due to weather; tickets remain valid.",
        "cancel": f"{base} is cancelled due to weather; refunds are automatic.",
        "move_indoors": f"{base} moves indoors{extra}.",
        "reschedule": f"{base} is rescheduled{extra}; tickets remain valid.",
    }
    return wording[decision]


def decide(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    decision: str,
    decided_at: str,
    decider: str,
    rationale: str,
    delay_minutes: int = 0,
    target_venue_code: str | None = None,
    target_stage_code: str | None = None,
    override_by: str = "",
    override_reason: str = "",
    channels: tuple[str, ...] | None = None,
    assessment_id: int | None = None,
) -> dict[str, Any]:
    """Record and enact a weather decision for a performance.

    Proceed is refused while a hold is active or lightning is inside
    the radius -- no override clears lightning -- and a red assessment
    needs a named override with a reason. Mitigations (delay,
    extension, postpone, cancel, move indoors) need no override.
    The decision supersedes the previous active decision, snapshots
    refund exposure, and raises audience-communication tasks.
    """
    _choice(decision, DECISIONS, "decision")
    if decision == "reschedule":
        raise ValidationError("rescheduling goes through an accepted proposal", code="use_proposal")
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] not in ("scheduled", "on_sale"):
            raise StateError(
                f"performance #{performance_id} is {performance['status']};"
                " weather decisions need a live performance",
                code="performance_not_live",
            )
        decided = parse_datetime(decided_at, "decided_at")
        starts = parse_datetime(str(performance["starts_at"]))
        ends = parse_datetime(str(performance["ends_at"]))
        if decided >= ends:
            raise StateError(
                f"performance #{performance_id} ended at {performance['ends_at']}",
                code="performance_over",
            )
        if decision == "interval_extension" and decided < starts:
            raise StateError(
                "an interval extension is decided during the performance",
                code="not_started",
            )
        if decision in ("delay", "interval_extension"):
            bounded_int(delay_minutes, "delay_minutes", minimum=5, maximum=240)
        elif delay_minutes:
            raise ValidationError(
                "delay_minutes only applies to delay/interval_extension", code="bad_field"
            )
        if bool(override_by.strip()) != bool(override_reason.strip()):
            raise ValidationError(
                "an override needs both a name and a reason", code="override_incomplete"
            )
        chosen_channels = DECISION_CHANNELS[decision] if channels is None else channels
        for channel in chosen_channels:
            _choice(channel, CHANNELS, "channel")
        if len(set(chosen_channels)) != len(chosen_channels):
            raise ValidationError("channels must not repeat", code="duplicate_channel")
        target_stage = None
        if decision == "move_indoors":
            if not target_venue_code or not target_stage_code:
                raise ValidationError(
                    "move_indoors needs a target venue and stage", code="target_required"
                )
            target_stage = venues.get_stage(conn, target_venue_code, target_stage_code)
            if int(target_stage["id"]) == int(performance["stage_id"]):
                raise StateError("the performance is already on that stage", code="no_change")
            if target_stage["stage_type"] == "outdoor":
                raise StateError(
                    f"stage {target_stage['code']} is outdoor; moving there changes nothing",
                    code="target_outdoor",
                )
            if target_stage["status"] != "active":
                raise StateError(
                    f"stage {target_stage['code']} is {target_stage['status']}",
                    code="stage_not_active",
                )
        elif target_venue_code or target_stage_code:
            raise ValidationError("a target stage only applies to move_indoors", code="bad_field")

        exposure = refund_exposure(conn, performance_id)
        refunded = 0
        new_starts: datetime | None = None
        extra = ""
        if assessment_id is not None:
            stored = _assessment_view(conn, assessment_id)
            if int(stored["performance_id"]) != performance_id:
                raise ValidationError(
                    "that assessment belongs to another performance", code="wrong_performance"
                )
            assessed = parse_datetime(str(stored["assessed_at"]))
            if assessed > decided or decided - assessed > timedelta(hours=ASSESSMENT_STALE_HOURS):
                raise StateError(
                    f"assessment #{assessment_id} is stale for a decision at"
                    f" {format_datetime(decided)}; assess again",
                    code="assessment_stale",
                )
            assessment = stored
        else:
            computed = _assess(conn, performance, decided)
            assessment_id = _store_assessment(conn, actor, computed)
            assessment = _assessment_view(conn, assessment_id)
        hold = active_hold(conn, performance_id)
        if decision == "proceed":
            if hold is not None:
                raise StateError(
                    f"performance #{performance_id} is on a {hold['kind']} hold"
                    f" since {hold['started_at']}; clear it before proceeding",
                    code="hold_active",
                )
            if assessment["lightning_within_radius"]:
                raise StateError(
                    "lightning is inside the radius; the performance stays held"
                    " regardless of any override",
                    code="lightning_hold",
                )
            if assessment["level"] == "red" and not override_by.strip():
                raise StateError(
                    "a red assessment cannot proceed without a named override" " and a reason",
                    code="override_required",
                )
        if decision == "delay":
            new_starts = starts + timedelta(minutes=delay_minutes)
            duplicate = conn.execute(
                "SELECT id FROM performances WHERE production_id = ?"
                " AND starts_at = ? AND id != ?",
                (
                    performance["production_id"],
                    format_datetime(new_starts),
                    performance_id,
                ),
            ).fetchone()
            if duplicate is not None:
                raise ConflictError(
                    "the production already has a performance at the delayed curtain",
                    code="performance_exists",
                )
            _check_stage_window(
                conn,
                performance,
                stage_id=int(performance["stage_id"]),
                stage_code=str(performance["stage_code"]),
                start=new_starts,
                end=new_starts + (ends - starts),
            )
            conn.execute(
                "UPDATE performances SET starts_at = ? WHERE id = ?",
                (format_datetime(new_starts), performance_id),
            )
            extra = f" by {delay_minutes} minutes to {format_datetime(new_starts)}"
        elif decision == "interval_extension":
            extra = f" by {delay_minutes} minutes"
        elif decision == "postpone":
            conn.execute(
                "UPDATE performances SET status = 'postponed' WHERE id = ?",
                (performance_id,),
            )
        elif decision == "cancel":
            refunded = boxoffice.cancel_performance_tickets(conn, performance_id)
            conn.execute(
                "UPDATE performances SET status = 'cancelled' WHERE id = ?",
                (performance_id,),
            )
        elif decision == "move_indoors":
            target_stage = require_not_none(target_stage, "target_stage")
            capacity = venues.stage_seat_count(conn, int(target_stage["id"]))
            if capacity < int(exposure["sold_tickets"]):
                raise StateError(
                    f"stage {target_stage['code']} seats {capacity} but"
                    f" {exposure['sold_tickets']} tickets are sold",
                    code="target_too_small",
                )
            window_start = max(decided, starts)
            _check_stage_window(
                conn,
                performance,
                stage_id=int(target_stage["id"]),
                stage_code=str(target_stage["code"]),
                start=window_start,
                end=ends,
            )
            conn.execute(
                "UPDATE performances SET stage_id = ?, capacity = ? WHERE id = ?",
                (target_stage["id"], capacity, performance_id),
            )
            extra = f" to {target_venue_code}/{target_stage['code']}".upper()
        conn.execute(
            "UPDATE weather_decisions SET status = 'superseded'"
            " WHERE performance_id = ? AND status = 'active'",
            (performance_id,),
        )
        cursor = conn.execute(
            "INSERT INTO weather_decisions (performance_id, assessment_id,"
            " decided_at, decision, decider, rationale, delay_minutes,"
            " new_starts_at, target_stage_id, override_by, override_reason,"
            " refund_exposure_cents, refunded_cents)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                performance_id,
                assessment_id,
                format_datetime(decided),
                decision,
                clean_text(decider, "decider", max_length=120),
                clean_text(rationale, "rationale", max_length=1000),
                delay_minutes,
                format_datetime(new_starts) if new_starts else None,
                int(target_stage["id"]) if target_stage else None,
                clean_text(override_by, "override_by", max_length=120, allow_empty=True),
                clean_text(override_reason, "override_reason", max_length=1000, allow_empty=True),
                int(exposure["exposure_cents"]),
                refunded,
            ),
        )
        decision_id = int(cursor.lastrowid or 0)
        _raise_tasks(
            conn,
            decision_id=decision_id,
            performance=performance,
            decision=decision,
            decided=decided,
            channels=chosen_channels,
            audience=int(exposure["buyers"]),
            message=_decision_message(decision, performance, extra),
        )
        audit.record(
            conn,
            actor,
            "weather.decide",
            "weather_decision",
            decision_id,
            {
                "performance_id": performance_id,
                "decision": decision,
                "level": assessment["level"],
                "refund_exposure_cents": exposure["exposure_cents"],
                "refunded_cents": refunded,
            },
        )
    return _decision_view(conn, decision_id)


def list_decisions(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    decision: str | None = None,
) -> list[dict[str, Any]]:
    """List weather decisions, newest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if decision is not None:
        clauses.append("decision = ?")
        params.append(_choice(decision, DECISIONS, "decision"))
    return _list(
        conn,
        "weather_decisions",
        clauses,
        params,
        "decided_at DESC, id DESC",
        lambda i: _decision_view(conn, i),
    )


# ------------------------------------------------------------------ proposals


def _proposal_view(conn: sqlite3.Connection, proposal_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pr.code AS production_code, pf.starts_at AS original_starts_at,"
        " st.code AS stage_code, v.code AS venue_code"
        " FROM weather_reschedule_proposals p"
        " JOIN performances pf ON pf.id = p.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id"
        " JOIN stages st ON st.id = pf.stage_id"
        " JOIN venues v ON v.id = st.venue_id WHERE p.id = ?",
        (proposal_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        raise NotFoundError(f"proposal #{proposal_id} does not exist", code="proposal_not_found")
    return view


def generate_proposals(
    conn: sqlite3.Connection,
    actor: str,
    performance_id: int,
    *,
    at: str,
    search_days: int = 14,
    max_results: int = 5,
) -> list[dict[str, Any]]:
    """Offer the next free slots on the same stage for a postponed show.

    Candidates keep the original curtain time on following days, with
    matinee (14:00) and evening (19:30) alternatives, and must clear
    other performances, rehearsals and diary holds on the stage.
    Generating again supersedes the previous open proposals.
    """
    bounded_int(search_days, "search_days", minimum=1, maximum=60)
    bounded_int(max_results, "max_results", minimum=1, maximum=20)
    with mutate(conn):
        performance = _performance(conn, performance_id)
        if performance["status"] != "postponed":
            raise StateError(
                f"performance #{performance_id} is {performance['status']};"
                " proposals are for postponed performances",
                code="not_postponed",
            )
        generated = parse_datetime(at, "at")
        starts = parse_datetime(str(performance["starts_at"]))
        duration = parse_datetime(str(performance["ends_at"])) - starts
        candidates: list[datetime] = []
        for offset in range(1, search_days + 1):
            day = (starts + timedelta(days=offset)).date()
            for hour, minute in ((starts.hour, starts.minute), (14, 0), (19, 30)):
                candidate = datetime(day.year, day.month, day.day, hour, minute)
                if candidate > generated and candidate not in candidates:
                    candidates.append(candidate)
        candidates.sort()
        chosen: list[datetime] = []
        rejected: list[dict[str, str]] = []
        for candidate in candidates:
            if len(chosen) >= max_results:
                break
            duplicate = conn.execute(
                "SELECT id FROM performances WHERE production_id = ? AND starts_at = ?"
                " AND id != ?",
                (performance["production_id"], format_datetime(candidate), performance_id),
            ).fetchone()
            if duplicate is not None:
                rejected.append(
                    {
                        "starts_at": format_datetime(candidate),
                        "reason_code": "duplicate_performance",
                        "reason": "the production already has a performance at this time",
                    }
                )
                continue
            try:
                _check_stage_window(
                    conn,
                    performance,
                    stage_id=int(performance["stage_id"]),
                    stage_code=str(performance["stage_code"]),
                    start=candidate,
                    end=candidate + duration,
                )
            except ConflictError as exc:
                # Only a genuine stage clash rejects a candidate; any
                # other conflict is a bug and must surface, not be
                # absorbed into the skipped list. Rejections are kept
                # with their reasons in the audit row below.
                if exc.code not in ("stage_double_booked", "diary_hold"):
                    raise
                rejected.append(
                    {
                        "starts_at": format_datetime(candidate),
                        "reason_code": exc.code,
                        "reason": str(exc),
                    }
                )
                continue
            chosen.append(candidate)
        conn.execute(
            "UPDATE weather_reschedule_proposals SET status = 'superseded'"
            " WHERE performance_id = ? AND status = 'proposed'",
            (performance_id,),
        )
        proposal_ids: list[int] = []
        for rank, candidate in enumerate(chosen, start=1):
            cursor = conn.execute(
                "INSERT INTO weather_reschedule_proposals (performance_id,"
                " proposed_starts_at, generated_at, generated_by, rank)"
                " VALUES (?, ?, ?, ?, ?)",
                (
                    performance_id,
                    format_datetime(candidate),
                    format_datetime(generated),
                    clean_text(actor, "generated_by", max_length=120),
                    rank,
                ),
            )
            proposal_ids.append(int(cursor.lastrowid or 0))
        audit.record(
            conn,
            actor,
            "weather.proposals_generate",
            "performance",
            performance_id,
            {"proposals": len(proposal_ids), "rejected_candidates": rejected},
        )
    return [_proposal_view(conn, proposal_id) for proposal_id in proposal_ids]


def list_proposals(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List reschedule proposals."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, PROPOSAL_STATUSES, "status"))
    return _list(
        conn,
        "weather_reschedule_proposals",
        clauses,
        params,
        "performance_id, rank, id",
        lambda i: _proposal_view(conn, i),
    )


def accept_proposal(
    conn: sqlite3.Connection,
    actor: str,
    proposal_id: int,
    *,
    decided_at: str,
    decider: str,
    rationale: str,
    channels: tuple[str, ...] | None = None,
) -> dict[str, Any]:
    """Accept a proposal: move the performance and tell the audience.

    The slot is re-checked at acceptance (the diary may have moved),
    tickets travel with the performance, and it returns on sale if
    tickets were sold, otherwise to scheduled.
    """
    with mutate(conn):
        proposal = _proposal_view(conn, proposal_id)
        if proposal["status"] != "proposed":
            raise StateError(
                f"proposal #{proposal_id} is {proposal['status']}", code="not_proposed"
            )
        performance = _performance(conn, int(proposal["performance_id"]))
        if performance["status"] != "postponed":
            raise StateError(
                f"performance #{performance['id']} is {performance['status']}, not postponed",
                code="not_postponed",
            )
        decided = parse_datetime(decided_at, "decided_at")
        new_starts = parse_datetime(str(proposal["proposed_starts_at"]))
        if new_starts <= decided:
            raise StateError(
                f"the proposed slot {proposal['proposed_starts_at']} has passed",
                code="proposal_expired",
            )
        chosen_channels = DECISION_CHANNELS["reschedule"] if channels is None else channels
        for channel in chosen_channels:
            _choice(channel, CHANNELS, "channel")
        exposure = refund_exposure(conn, int(performance["id"]))
        duration = parse_datetime(str(performance["ends_at"])) - parse_datetime(
            str(performance["starts_at"])
        )
        _check_stage_window(
            conn,
            performance,
            stage_id=int(performance["stage_id"]),
            stage_code=str(performance["stage_code"]),
            start=new_starts,
            end=new_starts + duration,
        )
        sold = int(exposure["sold_tickets"])
        new_status = "on_sale" if sold else "scheduled"
        conn.execute(
            "UPDATE performances SET starts_at = ?, status = ? WHERE id = ?",
            (format_datetime(new_starts), new_status, performance["id"]),
        )
        conn.execute(
            "UPDATE weather_reschedule_proposals SET status = 'superseded'"
            " WHERE performance_id = ? AND status = 'proposed' AND id != ?",
            (performance["id"], proposal_id),
        )
        conn.execute(
            "UPDATE weather_reschedule_proposals SET status = 'accepted',"
            " decided_at = ?, decided_by = ?, decision_note = ? WHERE id = ?",
            (
                format_datetime(decided),
                clean_text(decider, "decider", max_length=120),
                clean_text(rationale, "rationale", max_length=1000),
                proposal_id,
            ),
        )
        conn.execute(
            "UPDATE weather_decisions SET status = 'superseded'"
            " WHERE performance_id = ? AND status = 'active'",
            (performance["id"],),
        )
        cursor = conn.execute(
            "INSERT INTO weather_decisions (performance_id, decided_at, decision,"
            " decider, rationale, new_starts_at, refund_exposure_cents)"
            " VALUES (?, ?, 'reschedule', ?, ?, ?, ?)",
            (
                performance["id"],
                format_datetime(decided),
                clean_text(decider, "decider", max_length=120),
                clean_text(rationale, "rationale", max_length=1000),
                format_datetime(new_starts),
                int(exposure["exposure_cents"]),
            ),
        )
        decision_id = int(cursor.lastrowid or 0)
        _raise_tasks(
            conn,
            decision_id=decision_id,
            performance=performance,
            decision="reschedule",
            decided=decided,
            channels=chosen_channels,
            audience=int(exposure["buyers"]),
            message=_decision_message(
                "reschedule", performance, f" to {format_datetime(new_starts)}"
            ),
        )
        audit.record(
            conn,
            actor,
            "weather.proposal_accept",
            "weather_reschedule_proposal",
            proposal_id,
            {"performance_id": performance["id"], "new_starts_at": format_datetime(new_starts)},
        )
    result = _proposal_view(conn, proposal_id)
    result["decision"] = _decision_view(conn, decision_id)
    result["performance_status"] = new_status
    return result


def reject_proposal(
    conn: sqlite3.Connection,
    actor: str,
    proposal_id: int,
    *,
    decided_at: str,
    decider: str,
    note: str,
) -> dict[str, Any]:
    """Reject one reschedule proposal, keeping the others open."""
    with mutate(conn):
        proposal = _proposal_view(conn, proposal_id)
        if proposal["status"] != "proposed":
            raise StateError(
                f"proposal #{proposal_id} is {proposal['status']}", code="not_proposed"
            )
        decided = parse_datetime(decided_at, "decided_at")
        conn.execute(
            "UPDATE weather_reschedule_proposals SET status = 'rejected',"
            " decided_at = ?, decided_by = ?, decision_note = ? WHERE id = ?",
            (
                format_datetime(decided),
                clean_text(decider, "decider", max_length=120),
                clean_text(note, "note", max_length=1000),
                proposal_id,
            ),
        )
        audit.record(
            conn,
            actor,
            "weather.proposal_reject",
            "weather_reschedule_proposal",
            proposal_id,
            {"performance_id": proposal["performance_id"]},
        )
    return _proposal_view(conn, proposal_id)


# ---------------------------------------------------------------------- tasks


def list_tasks(
    conn: sqlite3.Connection,
    *,
    performance_id: int | None = None,
    status: str | None = None,
    channel: str | None = None,
    overdue_at: str | None = None,
) -> list[dict[str, Any]]:
    """List audience-communication tasks, earliest due first."""
    clauses: list[str] = []
    params: list[Any] = []
    if performance_id is not None:
        _performance(conn, performance_id)
        clauses.append("performance_id = ?")
        params.append(performance_id)
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, TASK_STATUSES, "status"))
    if channel is not None:
        clauses.append("channel = ?")
        params.append(_choice(channel, CHANNELS, "channel"))
    if overdue_at is not None:
        clauses.append("status = 'pending' AND due_at < ?")
        params.append(format_datetime(parse_datetime(overdue_at, "overdue_at")))
    return _list(
        conn, "weather_comm_tasks", clauses, params, "due_at, id", lambda i: _task_view(conn, i)
    )


def _settle_task(
    conn: sqlite3.Connection,
    actor: str,
    task_id: int,
    *,
    status: str,
    at: str,
    note: str,
) -> dict[str, Any]:
    with mutate(conn):
        task = _task_view(conn, task_id)
        if task["status"] != "pending":
            raise StateError(f"task #{task_id} is already {task['status']}", code="task_settled")
        moment = parse_datetime(at, "at")
        conn.execute(
            "UPDATE weather_comm_tasks SET status = ?, completed_at = ?,"
            " completed_by = ?, completion_note = ? WHERE id = ?",
            (
                status,
                format_datetime(moment),
                clean_text(actor, "completed_by", max_length=120),
                clean_text(note, "note", max_length=1000),
                task_id,
            ),
        )
        audit.record(
            conn,
            actor,
            f"weather.task_{status}",
            "weather_comm_task",
            task_id,
            {"performance_id": task["performance_id"], "channel": task["channel"]},
        )
    view = _task_view(conn, task_id)
    view["late"] = format_datetime(moment) > str(task["due_at"])
    return view


def complete_task(
    conn: sqlite3.Connection, actor: str, task_id: int, *, at: str, note: str
) -> dict[str, Any]:
    """Mark a communication task done, flagging late completion."""
    return _settle_task(conn, actor, task_id, status="done", at=at, note=note)


def waive_task(
    conn: sqlite3.Connection, actor: str, task_id: int, *, at: str, note: str
) -> dict[str, Any]:
    """Waive a communication task with a recorded reason."""
    return _settle_task(conn, actor, task_id, status="waived", at=at, note=note)


# -------------------------------------------------------------------- reports


def decision_history(
    conn: sqlite3.Connection,
    *,
    from_at: str | None = None,
    to_at: str | None = None,
    decision: str | None = None,
) -> list[dict[str, Any]]:
    """Decision log across performances, oldest first."""
    clauses: list[str] = []
    params: list[Any] = []
    if from_at is not None:
        clauses.append("decided_at >= ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("decided_at < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    if decision is not None:
        clauses.append("decision = ?")
        params.append(_choice(decision, DECISIONS, "decision"))
    return _list(
        conn,
        "weather_decisions",
        clauses,
        params,
        "decided_at, id",
        lambda i: _decision_view(conn, i),
    )


def forecast_accuracy(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    from_at: str | None = None,
    to_at: str | None = None,
) -> list[dict[str, Any]]:
    """Forecast-versus-observed accuracy per source.

    Each forecast is matched with the observations inside its valid
    window at the same venue. Errors are mean absolute errors in the
    scaled units; rain uses a Brier-style score in basis points
    (forecast probability against whether rain actually fell), and
    lightning is scored as hits / misses / false alarms at 10km.
    """
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("f.venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if from_at is not None:
        clauses.append("f.valid_from >= ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("f.valid_from < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    forecasts = rows_list(
        conn.execute(
            "SELECT f.*, s.code AS source_code FROM weather_forecasts f"
            f" JOIN weather_sources s ON s.id = f.source_id {where}"
            " ORDER BY s.code, f.valid_from",
            params,
        ).fetchall()
    )
    by_source: dict[str, dict[str, Any]] = {}
    for forecast in forecasts:
        bucket = by_source.setdefault(
            str(forecast["source_code"]),
            {
                "source_code": forecast["source_code"],
                "forecasts": 0,
                "matched": 0,
                "_wind_err": 0,
                "_gust_err": 0,
                "_temp_err": 0,
                "_brier": 0,
                "lightning_hits": 0,
                "lightning_misses": 0,
                "lightning_false_alarms": 0,
            },
        )
        bucket["forecasts"] += 1
        observations = rows_list(
            conn.execute(
                "SELECT * FROM weather_observations WHERE venue_id = ?"
                " AND observed_at >= ? AND observed_at <= ?",
                (forecast["venue_id"], forecast["valid_from"], forecast["valid_to"]),
            ).fetchall()
        )
        if not observations:
            continue
        bucket["matched"] += 1
        count = len(observations)
        avg_wind = sum(int(o["wind_kph_x10"]) for o in observations) // count
        avg_gust = sum(int(o["gust_kph_x10"]) for o in observations) // count
        avg_temp = sum(int(o["temp_c_x10"]) for o in observations) // count
        forecast_temp = (int(forecast["temp_min_c_x10"]) + int(forecast["temp_max_c_x10"])) // 2
        bucket["_wind_err"] += abs(int(forecast["wind_kph_x10"]) - avg_wind)
        bucket["_gust_err"] += abs(int(forecast["gust_kph_x10"]) - avg_gust)
        bucket["_temp_err"] += abs(forecast_temp - avg_temp)
        rained = 1 if any(int(o["rain_mm_x10"]) > 0 for o in observations) else 0
        bucket["_brier"] += (int(forecast["rain_probability_bp"]) - rained * 10_000) ** 2 // 10_000
        predicted = (
            forecast["lightning_km_x10"] is not None and int(forecast["lightning_km_x10"]) <= 100
        )
        seen = any(
            o["lightning_km_x10"] is not None and int(o["lightning_km_x10"]) <= 100
            for o in observations
        )
        if predicted and seen:
            bucket["lightning_hits"] += 1
        elif seen and not predicted:
            bucket["lightning_misses"] += 1
        elif predicted and not seen:
            bucket["lightning_false_alarms"] += 1
    results: list[dict[str, Any]] = []
    for bucket in by_source.values():
        matched = int(bucket["matched"])
        results.append(
            {
                "source_code": bucket["source_code"],
                "forecasts": bucket["forecasts"],
                "matched": matched,
                "wind_mae_kph_x10": bucket["_wind_err"] // matched if matched else None,
                "gust_mae_kph_x10": bucket["_gust_err"] // matched if matched else None,
                "temp_mae_c_x10": bucket["_temp_err"] // matched if matched else None,
                "rain_brier_bp": bucket["_brier"] // matched if matched else None,
                "lightning_hits": bucket["lightning_hits"],
                "lightning_misses": bucket["lightning_misses"],
                "lightning_false_alarms": bucket["lightning_false_alarms"],
            }
        )
    return results


def holds_summary(
    conn: sqlite3.Connection, *, from_at: str | None = None, to_at: str | None = None
) -> list[dict[str, Any]]:
    """Hold count and duration per performance."""
    clauses: list[str] = []
    params: list[Any] = []
    if from_at is not None:
        clauses.append("h.started_at >= ?")
        params.append(format_datetime(parse_datetime(from_at, "from")))
    if to_at is not None:
        clauses.append("h.started_at < ?")
        params.append(format_datetime(parse_datetime(to_at, "to")))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = rows_list(
        conn.execute(
            "SELECT h.*, pr.code AS production_code, pf.starts_at,"
            " v.code AS venue_code FROM weather_holds h"
            " JOIN performances pf ON pf.id = h.performance_id"
            " JOIN productions pr ON pr.id = pf.production_id"
            " JOIN stages st ON st.id = pf.stage_id"
            " JOIN venues v ON v.id = st.venue_id"
            f" {where} ORDER BY h.started_at",
            params,
        ).fetchall()
    )
    by_performance: dict[int, dict[str, Any]] = {}
    for row in rows:
        bucket = by_performance.setdefault(
            int(row["performance_id"]),
            {
                "performance_id": int(row["performance_id"]),
                "production_code": row["production_code"],
                "venue_code": row["venue_code"],
                "starts_at": row["starts_at"],
                "holds": 0,
                "active": 0,
                "automatic": 0,
                "total_minutes": 0,
                "longest_minutes": 0,
            },
        )
        bucket["holds"] += 1
        bucket["automatic"] += int(row["automatic"])
        if row["status"] == "active":
            bucket["active"] += 1
        else:
            minutes = int(
                (
                    parse_datetime(str(row["cleared_at"])) - parse_datetime(str(row["started_at"]))
                ).total_seconds()
                // 60
            )
            bucket["total_minutes"] += minutes
            bucket["longest_minutes"] = max(int(bucket["longest_minutes"]), minutes)
    return list(by_performance.values())


def upcoming_at_risk(
    conn: sqlite3.Connection, *, at: str, within_hours: int = 72
) -> list[dict[str, Any]]:
    """Amber/red performances starting inside the lookahead window."""
    bounded_int(within_hours, "within_hours", minimum=1, maximum=24 * 30)
    moment = parse_datetime(at, "at")
    horizon = moment + timedelta(hours=within_hours)
    rows = conn.execute(
        "SELECT id FROM performances WHERE status IN ('scheduled', 'on_sale')"
        " AND starts_at >= ? AND starts_at < ? ORDER BY starts_at, id",
        (format_datetime(moment), format_datetime(horizon)),
    ).fetchall()
    results: list[dict[str, Any]] = []
    for row in rows:
        performance = _performance(conn, int(row["id"]))
        assessment = _assess(conn, performance, moment)
        if assessment["level"] == "green":
            continue
        assessment["exposure_cents"] = refund_exposure(conn, int(row["id"]))["exposure_cents"]
        results.append(assessment)
    results.sort(key=lambda item: (-LEVEL_RANK[str(item["level"])], str(item["starts_at"])))
    return results


def source_health(conn: sqlite3.Connection, *, at: str) -> list[dict[str, Any]]:
    """Freshness of every source: checks, forecasts, observations."""
    moment = parse_datetime(at, "at")
    results: list[dict[str, Any]] = []
    for source in list_sources(conn):
        flags: list[str] = []
        if source["status"] != "active":
            flags.append(f"status:{source['status']}")
        if source["last_checked_at"] is None:
            flags.append("never_checked")
        elif moment - parse_datetime(str(source["last_checked_at"])) > timedelta(
            days=SOURCE_CHECK_DAYS
        ):
            flags.append("check_overdue")
        if source["kind"] == "forecast_service":
            if source["latest_forecast_at"] is None:
                flags.append("no_forecast")
            elif moment - parse_datetime(str(source["latest_forecast_at"])) > timedelta(hours=24):
                flags.append("forecast_stale")
        if source["kind"] in ("station", "lightning_detector", "manual"):
            if source["latest_observation_at"] is None:
                flags.append("no_observation")
            elif moment - parse_datetime(str(source["latest_observation_at"])) > timedelta(hours=6):
                flags.append("observation_stale")
        results.append(
            {
                "source_code": source["code"],
                "venue_code": source["venue_code"],
                "kind": source["kind"],
                "status": source["status"],
                "last_checked_at": source["last_checked_at"],
                "latest_forecast_at": source["latest_forecast_at"],
                "latest_observation_at": source["latest_observation_at"],
                "flags": flags,
                "healthy": not flags,
            }
        )
    return results


def comm_backlog(conn: sqlite3.Connection, *, at: str) -> dict[str, Any]:
    """Overdue pending communication tasks, grouped by channel."""
    overdue = list_tasks(conn, overdue_at=at)
    by_channel: dict[str, int] = {}
    for task in overdue:
        by_channel[str(task["channel"])] = by_channel.get(str(task["channel"]), 0) + 1
    pending = conn.execute(
        "SELECT COUNT(*) AS n FROM weather_comm_tasks WHERE status = 'pending'"
    ).fetchone()["n"]
    return {"at": at, "pending": int(pending), "overdue": overdue, "by_channel": by_channel}


def performance_history(conn: sqlite3.Connection, performance_id: int) -> dict[str, Any]:
    """Everything weather knows about one performance."""
    performance = _performance(conn, performance_id)
    return {
        "performance": performance,
        "limits": limits_for_performance(conn, performance_id),
        "exposure": refund_exposure(conn, performance_id),
        "assessments": list_assessments(conn, performance_id=performance_id),
        "decisions": list_decisions(conn, performance_id=performance_id),
        "holds": list_holds(conn, performance_id=performance_id),
        "tasks": list_tasks(conn, performance_id=performance_id),
        "proposals": list_proposals(conn, performance_id=performance_id),
    }
