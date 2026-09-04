"""Environmental sustainability: carbon accounting for venue and company.

The house counts what it emits in integer grams of CO2e, never floats:
quantities are milli-units (1.5 kWh is ``1500``), money is cents, rates
are basis points.  An **emission factor** converts one whole unit of a
source -- a kilowatt-hour of grid electricity, a litre of diesel, a
passenger-kilometre flown, a kilogram of waste landfilled -- into grams,
and carries the dates it is in force.  Ranges for the same source and
unit may not overlap, so "the factor on that date" is always exactly one
row or an honest refusal.

**Meters** watch the building: readings must advance in time and never
backwards on the dial (a wrapping dial declares its rollover point and
the wrap is computed, not guessed); the first reading is a baseline.
**Activities** attribute emissions to a production, converting through
the factor in force on the day and snapshotting the grams, so later
factor revisions never rewrite history; mistakes are voided with a
reason, not deleted.  Waste activities double as the diversion ledger.

Around that ledger sit the management tools: a **carbon budget** per
production with an alert threshold, **reduction initiatives** that only
count savings once verified in writing, and **offsets** bought in
batches and retired against a production or a season, never more than
is held.  Reports give a production's footprint by category with budget,
diversion and net position; venue energy per performed performance;
every budget against actual; and the offset ledger.
"""

from __future__ import annotations

import re
import sqlite3
from datetime import date
from typing import Any

from cuelight import audit, people, productions, records, venues
from cuelight.db import mutate, row_dict, rows_list
from cuelight.errors import (
    ConflictError,
    NotFoundError,
    StateError,
    ValidationError,
    require_not_none,
)
from cuelight.validation import bounded_int, clean_code, clean_text, parse_date
from cuelight.validation import choice as _choice

SOURCE_KINDS = (
    "grid_electricity",
    "natural_gas",
    "diesel",
    "petrol",
    "flight",
    "rail",
    "freight",
    "waste_landfill",
    "waste_recycling",
    "waste_compost",
    "waste_reuse",
    "materials",
    "water",
    "other",
)
UNITS = ("kwh", "litre", "passenger_km", "tonne_km", "kg", "cubic_metre", "item")
CATEGORIES = ("energy", "travel", "freight", "materials", "waste", "water", "other")
_CATEGORY_SOURCES = {
    "energy": ("grid_electricity", "natural_gas", "diesel", "petrol"),
    "travel": ("flight", "rail"),
    "freight": ("freight",),
    "waste": ("waste_landfill", "waste_recycling", "waste_compost", "waste_reuse"),
    "materials": ("materials",),
    "water": ("water",),
    "other": ("other",),
}
SOURCE_CATEGORIES = {
    source: category for category, sources in _CATEGORY_SOURCES.items() for source in sources
}
DIVERTED_SOURCES = ("waste_recycling", "waste_compost", "waste_reuse")
UTILITIES = ("electricity", "gas", "water", "diesel")
UTILITY_UNITS = {
    "electricity": ("kwh",),
    "gas": ("cubic_metre", "kwh"),
    "water": ("cubic_metre",),
    "diesel": ("litre",),
}
UTILITY_SOURCES = {
    "electricity": "grid_electricity",
    "gas": "natural_gas",
    "water": "water",
    "diesel": "diesel",
}
READING_KINDS = ("actual", "estimated")
ACTIVITY_STATUSES = ("recorded", "void")
INITIATIVE_STATUSES = ("proposed", "approved", "in_progress", "completed", "rejected", "abandoned")
INITIATIVE_TRANSITIONS = {
    "proposed": ("approved", "rejected"),
    "approved": ("in_progress", "abandoned"),
    "in_progress": ("completed", "abandoned"),
    "completed": (),
    "rejected": (),
    "abandoned": (),
}
MAX_GRAMS = 1_000_000_000_000
_QUANTITY_RE = re.compile(r"^(\d+)(?:\.(\d{1,3}))?$")
_MASS_RE = re.compile(r"^(\d+)(?:\.(\d{1,6}))?\s*(g|kg|t)$")


def parse_quantity(value: str, field: str = "quantity") -> int:
    """Parse a decimal quantity into integer milli-units (``1.5`` -> 1500)."""
    match = _QUANTITY_RE.match(value.strip())
    if match is None:
        raise ValidationError(
            f"{field} must be a non-negative number with at most 3 decimals", code="bad_quantity"
        )
    milli = int(match.group(1)) * 1000
    if match.group(2):
        milli += int(match.group(2).ljust(3, "0"))
    return milli


def format_quantity(milliunits: int) -> str:
    """Render milli-units trimmed: ``1500`` -> ``1.5``, ``2000`` -> ``2``."""
    sign = "-" if milliunits < 0 else ""
    whole, frac = divmod(abs(milliunits), 1000)
    if frac == 0:
        return f"{sign}{whole}"
    return f"{sign}{whole}.{frac:03d}".rstrip("0")


def parse_grams(value: str, field: str = "grams") -> int:
    """Parse a mass like ``500g``, ``12.5kg`` or ``2t`` into integer grams."""
    match = _MASS_RE.match(value.strip().lower())
    if match is None:
        raise ValidationError(f"{field} must look like 500g, 12.5kg or 2t", code="bad_mass")
    scale = {"g": 1, "kg": 1_000, "t": 1_000_000}[match.group(3)]
    grams = int(match.group(1)) * scale
    if match.group(2):
        numerator = int(match.group(2)) * scale
        denominator = 10 ** len(match.group(2))
        if numerator % denominator:
            raise ValidationError(
                f"{field} is finer than one gram and cannot be recorded exactly", code="bad_mass"
            )
        grams += numerator // denominator
    return grams


def format_grams(grams: int) -> str:
    """Render grams as g / kg / t at kilogram precision or better."""
    sign = "-" if grams < 0 else ""
    absolute = abs(grams)
    if absolute >= 1_000_000:
        return f"{sign}{absolute // 1_000_000}.{(absolute % 1_000_000) // 1000:03d} t"
    if absolute >= 1_000:
        return f"{sign}{absolute // 1000}.{absolute % 1000:03d} kg"
    return f"{sign}{absolute} g"


def _grams_for(quantity_milliunits: int, grams_per_unit: int) -> int:
    """Convert milli-units through a factor, rounding half up to grams."""
    return (quantity_milliunits * grams_per_unit + 500) // 1000


def _bp(part: int, whole: int) -> int | None:
    """Basis points of ``part`` in ``whole``; ``None`` when whole is zero."""
    return None if whole == 0 else part * 10_000 // whole


def _view(row: sqlite3.Row | None, message: str, code: str) -> dict[str, Any]:
    view = row_dict(row)
    if view is None:
        raise NotFoundError(message, code=code)
    return view


# ------------------------------------------------------------------- factors


def _factor_view(conn: sqlite3.Connection, factor_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, (SELECT COUNT(*) FROM sustainability_activities a"
        " WHERE a.factor_id = f.id) AS activity_count"
        " FROM sustainability_factors f WHERE f.id = ?",
        (factor_id,),
    ).fetchone()
    view = _view(row, f"emission factor #{factor_id} does not exist", "factor_not_found")
    view["category"] = SOURCE_CATEGORIES[str(view["source_kind"])]
    return view


def get_factor(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one emission factor by code."""
    row = conn.execute(
        "SELECT id FROM sustainability_factors WHERE code = ?", (clean_code(code, "factor code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"emission factor {code} does not exist", code="factor_not_found")
    return _factor_view(conn, int(row["id"]))


def add_factor(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    source_kind: str,
    unit: str,
    grams_per_unit: int,
    effective_from: str,
    effective_to: str | None = None,
    source: str = "",
) -> dict[str, Any]:
    """Register a dated emission factor; ranges may not overlap.

    Overlap is judged per (source kind, unit): two grid factors per kWh
    can succeed each other but never both claim a date.
    """
    factor_code = clean_code(code, "factor code")
    source_kind = _choice(source_kind, SOURCE_KINDS, "source_kind")
    unit = _choice(unit, UNITS, "unit")
    grams = bounded_int(grams_per_unit, "grams_per_unit", minimum=0, maximum=100_000_000)
    starts = parse_date(effective_from, "effective_from")
    ends = parse_date(effective_to, "effective_to") if effective_to is not None else None
    if ends is not None and ends < starts:
        raise ValidationError("effective_to precedes effective_from", code="bad_range")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM sustainability_factors WHERE code = ?", (factor_code,)
        ).fetchone():
            raise ConflictError(f"factor {factor_code} already exists", code="factor_exists")
        clash = conn.execute(
            "SELECT code FROM sustainability_factors WHERE source_kind = ? AND unit = ?"
            " AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)",
            (source_kind, unit, (ends or date.max).isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"factor {clash['code']} already covers {source_kind} per {unit} in that range",
                code="factor_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO sustainability_factors (code, name, source_kind, unit,"
            " grams_per_unit, effective_from, effective_to, source)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                factor_code,
                clean_text(name, "name"),
                source_kind,
                unit,
                grams,
                starts.isoformat(),
                ends.isoformat() if ends else None,
                clean_text(source, "source", allow_empty=True),
            ),
        )
        factor_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.factor_add",
            "sustainability_factor",
            factor_id,
            {"code": factor_code, "source_kind": source_kind, "unit": unit},
        )
    return _factor_view(conn, factor_id)


def close_factor(
    conn: sqlite3.Connection, actor: str, code: str, *, effective_to: str
) -> dict[str, Any]:
    """End a factor's reign on a date, freeing later dates for a successor."""
    with mutate(conn):
        factor = get_factor(conn, code)
        ends = parse_date(effective_to, "effective_to")
        if ends.isoformat() < str(factor["effective_from"]):
            raise ValidationError("effective_to precedes effective_from", code="bad_range")
        if factor["effective_to"] is not None and ends.isoformat() >= str(factor["effective_to"]):
            raise StateError(
                f"factor {factor['code']} already ends {factor['effective_to']}",
                code="factor_closed",
            )
        conn.execute(
            "UPDATE sustainability_factors SET effective_to = ? WHERE id = ?",
            (ends.isoformat(), factor["id"]),
        )
        audit.record(
            conn,
            actor,
            "sustainability.factor_close",
            "sustainability_factor",
            int(factor["id"]),
            {"effective_to": ends.isoformat()},
        )
    return _factor_view(conn, int(factor["id"]))


def list_factors(
    conn: sqlite3.Connection, *, source_kind: str | None = None, on: str | None = None
) -> list[dict[str, Any]]:
    """List factors, optionally one source kind or those in force on a date."""
    clauses: list[str] = []
    params: list[Any] = []
    if source_kind is not None:
        clauses.append("source_kind = ?")
        params.append(_choice(source_kind, SOURCE_KINDS, "source_kind"))
    if on is not None:
        day = parse_date(on, "on").isoformat()
        clauses.append("effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)")
        params.extend([day, day])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM sustainability_factors {where}"
        " ORDER BY source_kind, unit, effective_from, code",
        params,
    ).fetchall()
    return [_factor_view(conn, int(row["id"])) for row in rows]


def factor_in_force(
    conn: sqlite3.Connection, source_kind: str, unit: str, on: str
) -> dict[str, Any]:
    """The single factor covering a source/unit on a date, or a refusal."""
    source_kind = _choice(source_kind, SOURCE_KINDS, "source_kind")
    unit = _choice(unit, UNITS, "unit")
    day = parse_date(on, "on").isoformat()
    rows = conn.execute(
        "SELECT id FROM sustainability_factors WHERE source_kind = ? AND unit = ?"
        " AND effective_from <= ? AND (effective_to IS NULL OR effective_to >= ?)",
        (source_kind, unit, day, day),
    ).fetchall()
    if not rows:
        raise NotFoundError(
            f"no {source_kind} factor per {unit} is in force on {day}", code="factor_not_in_force"
        )
    if len(rows) > 1:  # only reachable via imported data; never guess
        raise ConflictError(
            f"several {source_kind} factors per {unit} claim {day}", code="factor_overlap"
        )
    return _factor_view(conn, int(rows[0]["id"]))


# -------------------------------------------------------------------- meters


def _meter_view(conn: sqlite3.Connection, meter_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, v.code AS venue_code,"
        " (SELECT COUNT(*) FROM sustainability_meter_readings r WHERE r.meter_id = m.id)"
        " AS reading_count,"
        " (SELECT r.read_on FROM sustainability_meter_readings r WHERE r.meter_id = m.id"
        " ORDER BY r.read_on DESC, r.id DESC LIMIT 1) AS last_read_on,"
        " (SELECT r.reading_value FROM sustainability_meter_readings r WHERE r.meter_id = m.id"
        " ORDER BY r.read_on DESC, r.id DESC LIMIT 1) AS last_reading_value"
        " FROM sustainability_meters m JOIN venues v ON v.id = m.venue_id WHERE m.id = ?",
        (meter_id,),
    ).fetchone()
    return _view(row, f"meter #{meter_id} does not exist", "meter_not_found")


def get_meter(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one meter by code."""
    row = conn.execute(
        "SELECT id FROM sustainability_meters WHERE code = ?", (clean_code(code, "meter code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"meter {code} does not exist", code="meter_not_found")
    return _meter_view(conn, int(row["id"]))


def add_meter(
    conn: sqlite3.Connection,
    actor: str,
    *,
    venue_code: str,
    code: str,
    utility: str,
    unit: str,
    installed_on: str,
    serial: str = "",
    rollover_at: int | None = None,
) -> dict[str, Any]:
    """Register a utility meter at a venue."""
    meter_code = clean_code(code, "meter code")
    utility = _choice(utility, UTILITIES, "utility")
    unit = _choice(unit, ("kwh", "litre", "cubic_metre"), "unit")
    if unit not in UTILITY_UNITS[utility]:
        raise ValidationError(
            f"a {utility} meter reads {' or '.join(UTILITY_UNITS[utility])}, not {unit}",
            code="bad_unit",
        )
    installed = parse_date(installed_on, "installed_on")
    rollover = (
        bounded_int(rollover_at, "rollover_at", minimum=10, maximum=1_000_000_000)
        if rollover_at is not None
        else None
    )
    with mutate(conn):
        venue = venues.get_venue(conn, venue_code)
        if conn.execute(
            "SELECT id FROM sustainability_meters WHERE code = ?", (meter_code,)
        ).fetchone():
            raise ConflictError(f"meter {meter_code} already exists", code="meter_exists")
        cursor = conn.execute(
            "INSERT INTO sustainability_meters (venue_id, code, utility, unit, serial,"
            " installed_on, rollover_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                venue["id"],
                meter_code,
                utility,
                unit,
                clean_text(serial, "serial", allow_empty=True),
                installed.isoformat(),
                rollover,
            ),
        )
        meter_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.meter_add",
            "sustainability_meter",
            meter_id,
            {"code": meter_code, "venue_code": venue["code"], "utility": utility},
        )
    return _meter_view(conn, meter_id)


def retire_meter(
    conn: sqlite3.Connection, actor: str, code: str, *, retired_on: str
) -> dict[str, Any]:
    """Retire a meter; it takes no further readings."""
    with mutate(conn):
        meter = get_meter(conn, code)
        if meter["status"] == "retired":
            raise StateError(f"meter {meter['code']} is already retired", code="meter_retired")
        retired = parse_date(retired_on, "retired_on")
        if retired.isoformat() < str(meter["installed_on"]):
            raise ValidationError("retired_on precedes installed_on", code="bad_range")
        if meter["last_read_on"] is not None and retired.isoformat() < str(meter["last_read_on"]):
            raise ValidationError("retired_on precedes the last reading", code="bad_range")
        conn.execute(
            "UPDATE sustainability_meters SET status = 'retired', retired_on = ? WHERE id = ?",
            (retired.isoformat(), meter["id"]),
        )
        audit.record(
            conn,
            actor,
            "sustainability.meter_retire",
            "sustainability_meter",
            int(meter["id"]),
            {"retired_on": retired.isoformat()},
        )
    return _meter_view(conn, int(meter["id"]))


def list_meters(
    conn: sqlite3.Connection,
    *,
    venue_code: str | None = None,
    utility: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """List meters, optionally by venue, utility or status."""
    clauses: list[str] = []
    params: list[Any] = []
    if venue_code is not None:
        clauses.append("venue_id = ?")
        params.append(venues.get_venue(conn, venue_code)["id"])
    if utility is not None:
        clauses.append("utility = ?")
        params.append(_choice(utility, UTILITIES, "utility"))
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, ("active", "retired"), "status"))
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM sustainability_meters {where} ORDER BY code", params
    ).fetchall()
    return [_meter_view(conn, int(row["id"])) for row in rows]


def _reading_view(conn: sqlite3.Connection, reading_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, m.code AS meter_code, m.utility, m.unit, v.code AS venue_code,"
        " f.code AS factor_code FROM sustainability_meter_readings r"
        " JOIN sustainability_meters m ON m.id = r.meter_id"
        " JOIN venues v ON v.id = m.venue_id"
        " LEFT JOIN sustainability_factors f ON f.id = r.factor_id WHERE r.id = ?",
        (reading_id,),
    ).fetchone()
    view = _view(row, f"meter reading #{reading_id} does not exist", "reading_not_found")
    consumption, days = view["consumption_units"], view["period_days"]
    view["units_per_day_milliunits"] = (
        int(consumption) * 1000 // int(days) if consumption is not None and days else None
    )
    # Why grams_co2e is (or is not) present, stated explicitly rather
    # than leaving a silent NULL for the operator to guess at.
    if consumption is None:
        view["emissions_status"] = "no_consumption_period"
    elif view["factor_id"] is None:
        view["emissions_status"] = "no_factor_in_force"
    else:
        view["emissions_status"] = "computed"
    return view


def add_reading(
    conn: sqlite3.Connection,
    actor: str,
    *,
    meter_code: str,
    read_on: str,
    reading_value: int,
    kind: str = "actual",
    notes: str = "",
) -> dict[str, Any]:
    """Record a meter reading and compute the period's consumption.

    Readings must advance in time, so periods never overlap; the dial
    must not run backwards unless it wraps at a declared rollover point;
    an estimate may not follow an estimate.  The first reading is a
    baseline.  Grams are filled in when a factor for the meter's utility
    is in force on the reading date, and left empty when none is.
    """
    kind = _choice(kind, READING_KINDS, "kind")
    value = bounded_int(reading_value, "reading_value", minimum=0, maximum=1_000_000_000)
    read = parse_date(read_on, "read_on")
    with mutate(conn):
        meter = get_meter(conn, meter_code)
        if meter["status"] == "retired":
            raise StateError(f"meter {meter['code']} is retired", code="meter_retired")
        if read.isoformat() < str(meter["installed_on"]):
            raise ValidationError("read_on precedes the meter's installation", code="bad_range")
        rollover = meter["rollover_at"]
        if rollover is not None and value >= int(rollover):
            raise ValidationError(
                f"reading {value} is at or beyond the dial rollover {rollover}",
                code="reading_beyond_dial",
            )
        previous = conn.execute(
            "SELECT * FROM sustainability_meter_readings WHERE meter_id = ?"
            " ORDER BY read_on DESC, id DESC LIMIT 1",
            (meter["id"],),
        ).fetchone()
        consumption: int | None = None
        period_days: int | None = None
        if previous is not None:
            previous_on = parse_date(str(previous["read_on"]), "read_on")
            if read <= previous_on:
                raise ConflictError(
                    f"meter {meter['code']} already has a reading on or after {read.isoformat()};"
                    " periods may not overlap",
                    code="reading_overlap",
                )
            if kind == "estimated" and str(previous["kind"]) == "estimated":
                raise StateError(
                    "an estimated reading may not follow an estimated reading; take an actual one",
                    code="reading_estimated_twice",
                )
            period_days = (read - previous_on).days
            previous_value = int(previous["reading_value"])
            if value >= previous_value:
                consumption = value - previous_value
            elif rollover is not None:
                consumption = int(rollover) - previous_value + value
            else:
                raise ValidationError(
                    f"reading {value} runs backwards from {previous_value}"
                    " and the meter declares no rollover",
                    code="reading_backwards",
                )
        factor_id: int | None = None
        grams: int | None = None
        if consumption is not None:
            # A missing factor is a legitimate state (the reading still
            # records consumption), but it is not silent: the returned
            # view and the audit row both carry
            # emissions_status="no_factor_in_force" (see _reading_view).
            try:
                factor = factor_in_force(
                    conn,
                    UTILITY_SOURCES[str(meter["utility"])],
                    str(meter["unit"]),
                    read.isoformat(),
                )
            except NotFoundError:
                factor = None
            if factor is not None:
                factor_id = int(factor["id"])
                grams = _grams_for(consumption * 1000, int(factor["grams_per_unit"]))
        cursor = conn.execute(
            "INSERT INTO sustainability_meter_readings (meter_id, factor_id, read_on,"
            " reading_value, kind, consumption_units, period_days, grams_co2e, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                meter["id"],
                factor_id,
                read.isoformat(),
                value,
                kind,
                consumption,
                period_days,
                grams,
                clean_text(notes, "notes", allow_empty=True),
            ),
        )
        reading_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.reading_add",
            "sustainability_meter_reading",
            reading_id,
            {
                "meter_code": meter["code"],
                "consumption_units": consumption,
                "emissions_status": (
                    "no_consumption_period"
                    if consumption is None
                    else "no_factor_in_force"
                    if factor_id is None
                    else "computed"
                ),
            },
        )
    return _reading_view(conn, reading_id)


def list_readings(
    conn: sqlite3.Connection,
    *,
    meter_code: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List readings in date order, optionally for one meter or window."""
    clauses: list[str] = []
    params: list[Any] = []
    if meter_code is not None:
        clauses.append("r.meter_id = ?")
        params.append(get_meter(conn, meter_code)["id"])
    if since is not None:
        clauses.append("r.read_on >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("r.read_on <= ?")
        params.append(parse_date(until, "until").isoformat())
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT r.id FROM sustainability_meter_readings r {where} ORDER BY r.read_on, r.id", params
    ).fetchall()
    return [_reading_view(conn, int(row["id"])) for row in rows]


# ---------------------------------------------------------------- activities


def _activity_view(conn: sqlite3.Connection, activity_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT a.*, p.code AS production_code, f.code AS factor_code, f.unit,"
        " f.grams_per_unit FROM sustainability_activities a"
        " JOIN productions p ON p.id = a.production_id"
        " JOIN sustainability_factors f ON f.id = a.factor_id WHERE a.id = ?",
        (activity_id,),
    ).fetchone()
    return _view(row, f"activity #{activity_id} does not exist", "activity_not_found")


def add_activity(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    source_kind: str,
    unit: str,
    occurred_on: str,
    description: str,
    quantity_milliunits: int,
) -> dict[str, Any]:
    """Record an emission against a production at the factor in force.

    The factor is resolved by source, unit and date and the grams are
    snapshotted, so re-pricing carbon later never restates a past show.
    """
    source_kind = _choice(source_kind, SOURCE_KINDS, "source_kind")
    unit = _choice(unit, UNITS, "unit")
    quantity = bounded_int(
        quantity_milliunits, "quantity_milliunits", minimum=1, maximum=1_000_000_000_000
    )
    occurred = parse_date(occurred_on, "occurred_on")
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        factor = factor_in_force(conn, source_kind, unit, occurred.isoformat())
        grams = _grams_for(quantity, int(factor["grams_per_unit"]))
        cursor = conn.execute(
            "INSERT INTO sustainability_activities (production_id, factor_id, category,"
            " source_kind, occurred_on, description, quantity_milliunits, grams_co2e)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                production["id"],
                factor["id"],
                SOURCE_CATEGORIES[source_kind],
                source_kind,
                occurred.isoformat(),
                clean_text(description, "description"),
                quantity,
                grams,
            ),
        )
        activity_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.activity_add",
            "sustainability_activity",
            activity_id,
            {
                "production_code": production["code"],
                "source_kind": source_kind,
                "grams_co2e": grams,
            },
        )
    return _activity_view(conn, activity_id)


def void_activity(
    conn: sqlite3.Connection, actor: str, activity_id: int, *, voided_on: str, reason: str
) -> dict[str, Any]:
    """Void a mistaken activity with a reason; it leaves every report."""
    with mutate(conn):
        activity = _activity_view(conn, activity_id)
        if activity["status"] == "void":
            raise StateError(f"activity #{activity_id} is already void", code="activity_void")
        voided = parse_date(voided_on, "voided_on")
        if voided.isoformat() < str(activity["occurred_on"]):
            raise ValidationError("voided_on precedes occurred_on", code="bad_range")
        conn.execute(
            "UPDATE sustainability_activities SET status = 'void', voided_on = ?,"
            " void_reason = ? WHERE id = ?",
            (voided.isoformat(), clean_text(reason, "reason"), activity_id),
        )
        audit.record(
            conn,
            actor,
            "sustainability.activity_void",
            "sustainability_activity",
            activity_id,
            {"grams_co2e": activity["grams_co2e"]},
        )
    return _activity_view(conn, activity_id)


def list_activities(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    category: str | None = None,
    status: str | None = None,
    since: str | None = None,
    until: str | None = None,
) -> list[dict[str, Any]]:
    """List activities, optionally filtered; void ones only on request."""
    clauses = ["a.status = ?"]
    params: list[Any] = [_choice(status or "recorded", ACTIVITY_STATUSES, "status")]
    if production_code is not None:
        clauses.append("a.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if category is not None:
        clauses.append("a.category = ?")
        params.append(_choice(category, CATEGORIES, "category"))
    if since is not None:
        clauses.append("a.occurred_on >= ?")
        params.append(parse_date(since, "since").isoformat())
    if until is not None:
        clauses.append("a.occurred_on <= ?")
        params.append(parse_date(until, "until").isoformat())
    rows = conn.execute(
        "SELECT a.id FROM sustainability_activities a"
        f" WHERE {' AND '.join(clauses)} ORDER BY a.occurred_on, a.id",
        params,
    ).fetchall()
    return [_activity_view(conn, int(row["id"])) for row in rows]


def _gross_grams(conn: sqlite3.Connection, production_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(SUM(grams_co2e), 0) AS total FROM sustainability_activities"
        " WHERE production_id = ? AND status = 'recorded'",
        (production_id,),
    ).fetchone()
    return int(row["total"])


def waste_diversion(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """Waste streamed by one production and the share kept from landfill.

    Quantities are milli-kilograms (waste factors are per kg), so the
    diversion rate is exact integer basis points.
    """
    production = productions.get_production(conn, production_code)
    rows = rows_list(
        conn.execute(
            "SELECT source_kind, SUM(quantity_milliunits) AS quantity_milliunits,"
            " SUM(grams_co2e) AS grams_co2e, COUNT(*) AS activities"
            " FROM sustainability_activities WHERE production_id = ? AND status = 'recorded'"
            " AND category = 'waste' GROUP BY source_kind ORDER BY source_kind",
            (production["id"],),
        ).fetchall()
    )
    total = sum(int(row["quantity_milliunits"]) for row in rows)
    diverted = sum(
        int(row["quantity_milliunits"]) for row in rows if row["source_kind"] in DIVERTED_SOURCES
    )
    return {
        "production_code": production["code"],
        "streams": rows,
        "total_millikg": total,
        "diverted_millikg": diverted,
        "landfill_millikg": total - diverted,
        "diversion_bp": _bp(diverted, total),
    }


# ------------------------------------------------------------------- budgets


def _budget_view(conn: sqlite3.Connection, production_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT b.*, p.code AS production_code, p.title FROM sustainability_budgets b"
        " JOIN productions p ON p.id = b.production_id WHERE b.production_id = ?",
        (production_id,),
    ).fetchone()
    view = row_dict(row)
    if view is None:
        return None
    actual = _gross_grams(conn, production_id)
    budget, threshold = int(view["budget_grams"]), int(view["alert_threshold_bp"])
    view["actual_grams"] = actual
    view["remaining_grams"] = budget - actual
    view["used_bp"] = _bp(actual, budget)
    view["state"] = (
        "exceeded"
        if actual > budget
        else "warning"
        if actual * 10_000 >= budget * threshold
        else "ok"
    )
    return view


def set_budget(
    conn: sqlite3.Connection,
    actor: str,
    *,
    production_code: str,
    budget_grams: int,
    alert_threshold_bp: int = 8_000,
    notes: str = "",
) -> dict[str, Any]:
    """Set or revise a production's carbon budget, counting revisions."""
    grams = bounded_int(budget_grams, "budget_grams", minimum=1, maximum=MAX_GRAMS)
    threshold = bounded_int(alert_threshold_bp, "alert_threshold_bp", minimum=1, maximum=10_000)
    with mutate(conn):
        production = productions.get_production(conn, production_code)
        existing = _budget_view(conn, int(production["id"]))
        clean_notes = clean_text(notes, "notes", allow_empty=True)
        if existing is None:
            cursor = conn.execute(
                "INSERT INTO sustainability_budgets (production_id, budget_grams,"
                " alert_threshold_bp, notes) VALUES (?, ?, ?, ?)",
                (production["id"], grams, threshold, clean_notes),
            )
            budget_id = int(cursor.lastrowid or 0)
        else:
            budget_id = int(existing["id"])
            conn.execute(
                "UPDATE sustainability_budgets SET budget_grams = ?, alert_threshold_bp = ?,"
                " notes = ?, revision = revision + 1 WHERE id = ?",
                (grams, threshold, clean_notes, budget_id),
            )
        audit.record(
            conn,
            actor,
            "sustainability.budget_set",
            "sustainability_budget",
            budget_id,
            {"production_code": production["code"], "budget_grams": grams},
        )
    view = _budget_view(conn, int(production["id"]))
    view = require_not_none(view, "view")
    return view


def get_budget(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """One production's budget against actual, or a refusal if unset."""
    production = productions.get_production(conn, production_code)
    view = _budget_view(conn, int(production["id"]))
    if view is None:
        raise NotFoundError(
            f"production {production['code']} has no carbon budget", code="budget_not_found"
        )
    return view


def budget_report(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Every carbon budget against actual, closest to the wire first."""
    rows = conn.execute("SELECT production_id FROM sustainability_budgets").fetchall()
    views = [
        view for row in rows if (view := _budget_view(conn, int(row["production_id"]))) is not None
    ]
    return sorted(views, key=lambda v: (-int(v["used_bp"] or 0), str(v["production_code"])))


# --------------------------------------------------------------- initiatives


def _initiative_view(conn: sqlite3.Connection, initiative_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, p.code AS production_code, v.code AS venue_code, pe.code AS owner_code"
        " FROM sustainability_initiatives i"
        " LEFT JOIN productions p ON p.id = i.production_id"
        " LEFT JOIN venues v ON v.id = i.venue_id"
        " LEFT JOIN people pe ON pe.id = i.owner_id WHERE i.id = ?",
        (initiative_id,),
    ).fetchone()
    return _view(row, f"initiative #{initiative_id} does not exist", "initiative_not_found")


def get_initiative(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one reduction initiative by code."""
    row = conn.execute(
        "SELECT id FROM sustainability_initiatives WHERE code = ?",
        (clean_code(code, "initiative code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"initiative {code} does not exist", code="initiative_not_found")
    return _initiative_view(conn, int(row["id"]))


def add_initiative(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    title: str,
    category: str,
    proposed_on: str,
    production_code: str | None = None,
    venue_code: str | None = None,
    owner_code: str | None = None,
    estimated_saving_grams: int = 0,
    cost_cents: int = 0,
) -> dict[str, Any]:
    """Propose a reduction initiative for a production, a venue, or both."""
    initiative_code = clean_code(code, "initiative code")
    category = _choice(category, CATEGORIES, "category")
    estimated = bounded_int(
        estimated_saving_grams, "estimated_saving_grams", minimum=0, maximum=MAX_GRAMS
    )
    cost = bounded_int(cost_cents, "cost_cents", minimum=0, maximum=1_000_000_000)
    proposed = parse_date(proposed_on, "proposed_on")
    with mutate(conn):
        production_id = (
            productions.get_production(conn, production_code)["id"]
            if production_code is not None
            else None
        )
        venue_id = venues.get_venue(conn, venue_code)["id"] if venue_code is not None else None
        owner_id = people.get_person(conn, owner_code)["id"] if owner_code is not None else None
        if conn.execute(
            "SELECT id FROM sustainability_initiatives WHERE code = ?", (initiative_code,)
        ).fetchone():
            raise ConflictError(
                f"initiative {initiative_code} already exists", code="initiative_exists"
            )
        cursor = conn.execute(
            "INSERT INTO sustainability_initiatives (code, title, category, production_id,"
            " venue_id, owner_id, estimated_saving_grams, cost_cents, proposed_on)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                initiative_code,
                clean_text(title, "title"),
                category,
                production_id,
                venue_id,
                owner_id,
                estimated,
                cost,
                proposed.isoformat(),
            ),
        )
        initiative_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.initiative_add",
            "sustainability_initiative",
            initiative_id,
            {"code": initiative_code, "category": category},
        )
    return _initiative_view(conn, initiative_id)


def set_initiative_status(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    status: str,
    *,
    on: str,
    verified_saving_grams: int | None = None,
    actual_cost_cents: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Walk an initiative through its states; completion verifies savings.

    Completing demands a verified saving figure and a written note --
    estimated savings are a hope, verified savings are the report.
    """
    status = _choice(status, INITIATIVE_STATUSES, "status")
    with mutate(conn):
        initiative = get_initiative(conn, code)
        current = str(initiative["status"])
        if status not in INITIATIVE_TRANSITIONS[current]:
            raise StateError(
                f"initiative {initiative['code']} is {current} and cannot become {status}",
                code="initiative_transition",
            )
        day = parse_date(on, "on")
        if day.isoformat() < str(initiative["proposed_on"]):
            raise ValidationError("on precedes proposed_on", code="bad_range")
        updates: dict[str, Any] = {
            "status": status,
            "status_note": clean_text(note, "note", allow_empty=True),
        }
        if status == "in_progress":
            updates["started_on"] = day.isoformat()
        elif status == "completed":
            if verified_saving_grams is None:
                raise ValidationError(
                    "completing an initiative requires verified_saving_grams",
                    code="verified_saving_required",
                )
            updates["verified_saving_grams"] = bounded_int(
                verified_saving_grams, "verified_saving_grams", minimum=0, maximum=MAX_GRAMS
            )
            if not str(updates["status_note"]):
                raise ValidationError(
                    "completing an initiative requires a verification note",
                    code="verification_note_required",
                )
            if initiative["started_on"] is not None and day.isoformat() < str(
                initiative["started_on"]
            ):
                raise ValidationError("completion precedes the start date", code="bad_range")
            updates["completed_on"] = day.isoformat()
            if actual_cost_cents is not None:
                updates["cost_cents"] = bounded_int(
                    actual_cost_cents, "actual_cost_cents", minimum=0, maximum=1_000_000_000
                )
        elif status in ("rejected", "abandoned"):
            updates["closed_on"] = day.isoformat()
        assignments = records.assignments_sql(
            updates,
            frozenset(
                {
                    "closed_on",
                    "completed_on",
                    "cost_cents",
                    "started_on",
                    "status",
                    "status_note",
                    "verified_saving_grams",
                }
            ),
        )
        conn.execute(
            f"UPDATE sustainability_initiatives SET {assignments} WHERE id = ?",
            (*updates.values(), initiative["id"]),
        )
        audit.record(
            conn,
            actor,
            "sustainability.initiative_status",
            "sustainability_initiative",
            int(initiative["id"]),
            {"from": current, "to": status},
        )
    return _initiative_view(conn, int(initiative["id"]))


def list_initiatives(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    category: str | None = None,
    production_code: str | None = None,
) -> list[dict[str, Any]]:
    """List initiatives, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(_choice(status, INITIATIVE_STATUSES, "status"))
    if category is not None:
        clauses.append("category = ?")
        params.append(_choice(category, CATEGORIES, "category"))
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT id FROM sustainability_initiatives {where} ORDER BY code", params
    ).fetchall()
    return [_initiative_view(conn, int(row["id"])) for row in rows]


def initiatives_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Initiative pipeline: counts, estimated vs verified savings, cost."""
    rows = rows_list(
        conn.execute(
            "SELECT status, COUNT(*) AS initiatives,"
            " COALESCE(SUM(estimated_saving_grams), 0) AS estimated_grams,"
            " COALESCE(SUM(verified_saving_grams), 0) AS verified_grams,"
            " COALESCE(SUM(cost_cents), 0) AS cost_cents"
            " FROM sustainability_initiatives GROUP BY status"
        ).fetchall()
    )
    by_status = {str(row["status"]): row for row in rows}
    completed = by_status.get("completed", {})
    verified = int(completed.get("verified_grams", 0))
    completed_cost = int(completed.get("cost_cents", 0))
    return {
        "by_status": [
            {
                "status": status,
                "initiatives": int(by_status.get(status, {}).get("initiatives", 0)),
                "estimated_grams": int(by_status.get(status, {}).get("estimated_grams", 0)),
                "verified_grams": int(by_status.get(status, {}).get("verified_grams", 0)),
                "cost_cents": int(by_status.get(status, {}).get("cost_cents", 0)),
            }
            for status in INITIATIVE_STATUSES
        ],
        "verified_grams": verified,
        "completed_cost_cents": completed_cost,
        # Cents per verified tonne, rounded half up; None until verified.
        "cost_per_tonne_cents": (
            (completed_cost * 1_000_000 + verified // 2) // verified if verified else None
        ),
    }


# ------------------------------------------------------------------- offsets


def _offset_view(conn: sqlite3.Connection, offset_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, (SELECT COALESCE(SUM(r.grams), 0)"
        " FROM sustainability_offset_retirements r WHERE r.offset_id = o.id) AS retired_grams,"
        " (SELECT COUNT(*) FROM sustainability_offset_retirements r WHERE r.offset_id = o.id)"
        " AS retirement_count FROM sustainability_offsets o WHERE o.id = ?",
        (offset_id,),
    ).fetchone()
    view = _view(row, f"offset batch #{offset_id} does not exist", "offset_not_found")
    retired = int(view["retired_grams"])
    view["remaining_grams"] = int(view["grams_purchased"]) - retired
    view["status"] = (
        "held"
        if retired == 0
        else "fully_retired"
        if view["remaining_grams"] == 0
        else "partially_retired"
    )
    return view


def get_offset(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """Fetch one offset batch by code, with what remains held."""
    row = conn.execute(
        "SELECT id FROM sustainability_offsets WHERE code = ?", (clean_code(code, "offset code"),)
    ).fetchone()
    if row is None:
        raise NotFoundError(f"offset batch {code} does not exist", code="offset_not_found")
    return _offset_view(conn, int(row["id"]))


def buy_offset(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    provider: str,
    project: str,
    vintage_year: int,
    grams_purchased: int,
    purchased_on: str,
    price_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Buy a batch of offsets into the house's holding."""
    offset_code = clean_code(code, "offset code")
    grams = bounded_int(grams_purchased, "grams_purchased", minimum=1, maximum=MAX_GRAMS)
    price = bounded_int(price_cents, "price_cents", minimum=0, maximum=1_000_000_000)
    vintage = bounded_int(vintage_year, "vintage_year", minimum=1990, maximum=2100)
    purchased = parse_date(purchased_on, "purchased_on")
    with mutate(conn):
        if conn.execute(
            "SELECT id FROM sustainability_offsets WHERE code = ?", (offset_code,)
        ).fetchone():
            raise ConflictError(f"offset batch {offset_code} already exists", code="offset_exists")
        cursor = conn.execute(
            "INSERT INTO sustainability_offsets (code, provider, project, vintage_year,"
            " grams_purchased, price_cents, purchased_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                offset_code,
                clean_text(provider, "provider"),
                clean_text(project, "project"),
                vintage,
                grams,
                price,
                purchased.isoformat(),
                clean_text(notes, "notes", allow_empty=True),
            ),
        )
        offset_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.offset_buy",
            "sustainability_offset",
            offset_id,
            {"code": offset_code, "grams_purchased": grams, "price_cents": price},
        )
    return _offset_view(conn, offset_id)


def list_offsets(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """List offset batches with held/retired/remaining grams."""
    rows = conn.execute(
        "SELECT id FROM sustainability_offsets ORDER BY purchased_on, code"
    ).fetchall()
    return [_offset_view(conn, int(row["id"])) for row in rows]


def _retirement_view(conn: sqlite3.Connection, retirement_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, o.code AS offset_code, p.code AS production_code, s.code AS season_code"
        " FROM sustainability_offset_retirements r"
        " JOIN sustainability_offsets o ON o.id = r.offset_id"
        " LEFT JOIN productions p ON p.id = r.production_id"
        " LEFT JOIN seasons s ON s.id = r.season_id WHERE r.id = ?",
        (retirement_id,),
    ).fetchone()
    return _view(row, f"offset retirement #{retirement_id} does not exist", "retirement_not_found")


def retire_offset(
    conn: sqlite3.Connection,
    actor: str,
    *,
    offset_code: str,
    grams: int,
    retired_on: str,
    production_code: str | None = None,
    season_code: str | None = None,
    reference: str = "",
) -> dict[str, Any]:
    """Retire held offsets against exactly one production or season.

    Retirement is final and capped at what the batch still holds: the
    same tonne can never neutralise two shows.
    """
    if (production_code is None) == (season_code is None):
        raise ValidationError(
            "retire against exactly one of a production or a season", code="retirement_target"
        )
    amount = bounded_int(grams, "grams", minimum=1, maximum=MAX_GRAMS)
    retired = parse_date(retired_on, "retired_on")
    with mutate(conn):
        # Re-read the holding inside the transaction so two retirements
        # racing the same batch cannot both spend the same grams.
        offset = get_offset(conn, offset_code)
        if retired.isoformat() < str(offset["purchased_on"]):
            raise ValidationError("retired_on precedes the purchase date", code="bad_range")
        production_id = (
            productions.get_production(conn, production_code)["id"]
            if production_code is not None
            else None
        )
        season_id = (
            productions.get_season(conn, season_code)["id"] if season_code is not None else None
        )
        held = _offset_view(conn, int(offset["id"]))
        if amount > int(held["remaining_grams"]):
            raise ConflictError(
                f"offset batch {held['code']} holds"
                f" {format_grams(int(held['remaining_grams']))};"
                f" cannot retire {format_grams(amount)}",
                code="offset_insufficient",
            )
        cursor = conn.execute(
            "INSERT INTO sustainability_offset_retirements (offset_id, production_id,"
            " season_id, grams, retired_on, reference) VALUES (?, ?, ?, ?, ?, ?)",
            (
                offset["id"],
                production_id,
                season_id,
                amount,
                retired.isoformat(),
                clean_text(reference, "reference", allow_empty=True),
            ),
        )
        retirement_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "sustainability.offset_retire",
            "sustainability_offset_retirement",
            retirement_id,
            {"offset_code": offset["code"], "grams": amount},
        )
    return _retirement_view(conn, retirement_id)


def _retired_grams(
    conn: sqlite3.Connection, *, production_id: int | None = None, season_id: int | None = None
) -> int:
    column = records.require_identifier(
        "production_id" if production_id is not None else "season_id",
        frozenset({"production_id", "season_id"}),
        "column",
    )
    row = conn.execute(
        "SELECT COALESCE(SUM(grams), 0) AS total"
        f" FROM sustainability_offset_retirements WHERE {column} = ?",
        (production_id if production_id is not None else season_id,),
    ).fetchone()
    return int(row["total"])


def net_position(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """A production's gross footprint, offsets retired, and net grams."""
    production = productions.get_production(conn, production_code)
    gross = _gross_grams(conn, int(production["id"]))
    retired = _retired_grams(conn, production_id=int(production["id"]))
    return {
        "production_code": production["code"],
        "title": production["title"],
        "gross_grams": gross,
        "retired_grams": retired,
        "net_grams": gross - retired,
        "coverage_bp": _bp(retired, gross),
        "carbon_neutral": gross > 0 and retired >= gross,
    }


def season_net_position(conn: sqlite3.Connection, season_code: str) -> dict[str, Any]:
    """A season's net: its productions' gross less all offsets retired
    against the season itself or against any of those productions."""
    season = productions.get_season(conn, season_code)
    row = conn.execute(
        "SELECT COALESCE(SUM(a.grams_co2e), 0) AS gross,"
        " COUNT(DISTINCT a.production_id) AS productions"
        " FROM sustainability_activities a JOIN productions p ON p.id = a.production_id"
        " WHERE p.season_id = ? AND a.status = 'recorded'",
        (season["id"],),
    ).fetchone()
    gross = int(row["gross"])
    via_row = conn.execute(
        "SELECT COALESCE(SUM(r.grams), 0) AS total FROM sustainability_offset_retirements r"
        " JOIN productions p ON p.id = r.production_id WHERE p.season_id = ?",
        (season["id"],),
    ).fetchone()
    retired = _retired_grams(conn, season_id=int(season["id"])) + int(via_row["total"])
    return {
        "season_code": season["code"],
        "productions": int(row["productions"]),
        "gross_grams": gross,
        "retired_grams": retired,
        "net_grams": gross - retired,
        "coverage_bp": _bp(retired, gross),
        "carbon_neutral": gross > 0 and retired >= gross,
    }


def offset_ledger_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """The offset book: bought, retired, held, spend and price per tonne."""
    batches = list_offsets(conn)
    purchased = sum(int(batch["grams_purchased"]) for batch in batches)
    retired = sum(int(batch["retired_grams"]) for batch in batches)
    spend = sum(int(batch["price_cents"]) for batch in batches)
    return {
        "batches": batches,
        "purchased_grams": purchased,
        "retired_grams": retired,
        "held_grams": purchased - retired,
        "spend_cents": spend,
        "price_per_tonne_cents": (
            (spend * 1_000_000 + purchased // 2) // purchased if purchased else None
        ),
    }


# ------------------------------------------------------------------- reports


def footprint_report(conn: sqlite3.Connection, production_code: str) -> dict[str, Any]:
    """One production's footprint by category and source, with budget,
    waste diversion and net position after offsets."""
    production = productions.get_production(conn, production_code)
    by_category = rows_list(
        conn.execute(
            "SELECT category, SUM(grams_co2e) AS grams_co2e, COUNT(*) AS activities"
            " FROM sustainability_activities WHERE production_id = ? AND status = 'recorded'"
            " GROUP BY category ORDER BY grams_co2e DESC, category",
            (production["id"],),
        ).fetchall()
    )
    by_source = rows_list(
        conn.execute(
            "SELECT source_kind, category, SUM(quantity_milliunits) AS quantity_milliunits,"
            " SUM(grams_co2e) AS grams_co2e, COUNT(*) AS activities"
            " FROM sustainability_activities WHERE production_id = ? AND status = 'recorded'"
            " GROUP BY source_kind, category ORDER BY grams_co2e DESC, source_kind",
            (production["id"],),
        ).fetchall()
    )
    gross = sum(int(row["grams_co2e"]) for row in by_category)
    for row in by_category + by_source:
        row["share_bp"] = _bp(int(row["grams_co2e"]), gross)
    return {
        "production_code": production["code"],
        "title": production["title"],
        "gross_grams": gross,
        "activities": sum(int(row["activities"]) for row in by_category),
        "by_category": by_category,
        "by_source": by_source,
        "budget": _budget_view(conn, int(production["id"])),
        "waste": waste_diversion(conn, str(production["code"])),
        "net": net_position(conn, str(production["code"])),
    }


def venue_energy_report(
    conn: sqlite3.Connection, venue_code: str, *, since: str | None = None, until: str | None = None
) -> dict[str, Any]:
    """Metered consumption at a venue, per performed performance.

    Consumption counts readings in the window (each reading's period
    ends on its date); performances count ``performed`` shows on the
    venue's stages starting in the window.  Grams sum only readings a
    factor covered; the rest are named unconverted, never guessed.
    """
    venue = venues.get_venue(conn, venue_code)
    since_day = parse_date(since, "since").isoformat() if since is not None else None
    until_day = parse_date(until, "until").isoformat() if until is not None else None
    if since_day is not None and until_day is not None and until_day < since_day:
        raise ValidationError("until precedes since", code="bad_range")
    clauses = ["m.venue_id = ?", "r.consumption_units IS NOT NULL"]
    params: list[Any] = [venue["id"]]
    if since_day is not None:
        clauses.append("r.read_on >= ?")
        params.append(since_day)
    if until_day is not None:
        clauses.append("r.read_on <= ?")
        params.append(until_day)
    rows = rows_list(
        conn.execute(
            "SELECT m.code AS meter_code, m.utility, m.unit, COUNT(*) AS readings,"
            " SUM(r.consumption_units) AS consumption_units, SUM(r.period_days) AS period_days,"
            " COALESCE(SUM(r.grams_co2e), 0) AS grams_co2e,"
            " SUM(CASE WHEN r.grams_co2e IS NULL THEN 1 ELSE 0 END) AS unconverted_readings"
            " FROM sustainability_meter_readings r"
            " JOIN sustainability_meters m ON m.id = r.meter_id"
            f" WHERE {' AND '.join(clauses)} GROUP BY m.id ORDER BY m.code",
            params,
        ).fetchall()
    )
    performance_clauses = ["st.venue_id = ?", "pf.status = 'performed'"]
    performance_params: list[Any] = [venue["id"]]
    if since_day is not None:
        performance_clauses.append("substr(pf.starts_at, 1, 10) >= ?")
        performance_params.append(since_day)
    if until_day is not None:
        performance_clauses.append("substr(pf.starts_at, 1, 10) <= ?")
        performance_params.append(until_day)
    performance_row = conn.execute(
        "SELECT COUNT(*) AS total FROM performances pf"
        " JOIN stages st ON st.id = pf.stage_id"
        f" WHERE {' AND '.join(performance_clauses)}",
        performance_params,
    ).fetchone()
    performances = int(performance_row["total"])
    for row in rows:
        row["consumption_per_performance_milliunits"] = (
            int(row["consumption_units"]) * 1000 // performances if performances else None
        )
        row["grams_per_performance"] = (
            int(row["grams_co2e"]) // performances if performances else None
        )
    return {
        "venue_code": venue["code"],
        "since": since_day,
        "until": until_day,
        "performances": performances,
        "meters": rows,
        "total_grams_co2e": sum(int(row["grams_co2e"]) for row in rows),
        "unconverted_readings": sum(int(row["unconverted_readings"]) for row in rows),
    }
