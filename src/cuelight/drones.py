"""Drone and aerial light-show operations: fleet, pilots, shows, gates.

A drone show is not a formation file with a warning label. It is a
set of aircraft of known class and weight, a named pilot in command
(PIC) whose licence covers every aircraft flown, geofence zones the
sorties stay inside, batteries with enough charge and health to
land with reserve, weather inside house minima, pre-flight checks
that passed, and an approval signed by somebody other than the PIC.
This module enforces that chain, and keeps the money exact in
integer cents.

House model (simplified, stated as such)
----------------------------------------
Aircraft and licence classes rank ``micro < light < medium <
heavy`` (``CLASS_RANK`` 1..4). A class also bounds maximum takeoff
weight: micro at most 249 g, light 250..4000 g, medium
4001..25000 g, heavy over 25000 g. The PIC must hold a current
licence whose rank is at least the rank of the heaviest aircraft
class in the show: a light licence does not cover a medium
aircraft, however experienced the pilot feels.

Battery consumption is a planning estimate, not telemetry. The
base drain in tenths of a percent per minute is micro 15, light
20, medium 25, heavy 30 (``CONSUMPTION_PCT_PER_MIN_X10``); flying
above three quarters of the aircraft's maximum speed adds 5 (half
a percent per minute). The estimate for a sortie rounds up to a
whole percent. A sortie may only be planned, and a show only
approved, when every battery still lands with
``BATTERY_RESERVE_PCT`` (20%) in hand after the cumulative planned
drain of all its sorties in that show. No battery flies below
``MIN_TAKEOFF_CHARGE_PCT`` (50%) charge or
``MIN_BATTERY_HEALTH_PCT`` (70%) health, or at or beyond
``MAX_BATTERY_CYCLES`` (500) cycles; crossing the health floor or
the cycle ceiling retires the pack.

House weather minima are per aircraft class: sustained wind at
most micro 20, light 30, medium 40, heavy 50 km/h
(``WIND_LIMIT_KMH``), gusts at most 15 km/h above the wind limit
for the class, and visibility at least 1000 m (1500 m for heavy).
The latest weather record governs: a show is judged against the
limits of the heaviest class it flies, and performance readiness
additionally demands a record for that performance no more than
``WEATHER_MAX_AGE_HOURS`` (6) hours before curtain and not after
it.

Rules are enforced, not merely recorded:

* a **unit** (aircraft) has a unique code and serial, a class
  consistent with its takeoff weight, maximum speed and altitude,
  accumulated flight minutes and a purchase cost. It walks
  ``active -> maintenance -> active`` under maintenance and hire
  damage, with ``retired`` terminal. A unit in maintenance or
  retired takes no sorties and no hires;
* **pilots** are active people with one licence record each:
  licence class, certified/expires window (expiry strictly after
  certification), suspension and reactivation. A suspended or
  expired licence counts for nothing at assessment, approval or
  readiness;
* a **show** (flight plan) belongs to a production and walks
  ``draft -> risk_assessed -> approved -> flown``, with
  ``retired`` from any live state. Risk assessment requires a
  current PIC licensed for every aircraft class in the show, at
  least one sortie and at least one zone. Approval requires the
  readiness gate below with no blockers, and the approver must
  not be the PIC (separation of duties, compared by name). An
  approved show is frozen: no new sorties, zones or PIC changes.
  A failing check or a critical incident drops it back to
  ``risk_assessed`` at once -- approval never survives contrary
  evidence. Completing the last planned sortie, or marking the
  show flown, walks it to ``flown`` and logs the cascade below;
* **zones** are geofences with a maximum altitude and a minimum
  distance from the audience. House minimum audience distances by
  kind are audience 30 m, performer 15 m, stage 5 m; an exclusion
  zone has a maximum altitude of zero and takes no sorties at
  all: the aircraft must never enter it;
* **sorties** run on active units with an assigned battery and
  zone, at or under the lower of the aircraft and zone altitude
  caps, at or under the aircraft's maximum speed, and no closer
  to the audience than the zone minimum. Sequence numbers are
  unique and must be contiguous from 1 before approval. A
  cancelled sortie keeps its sequence, so a gap it leaves blocks
  approval until the plan is renumbered by hand;
* **batteries** have a unique serial, cycles, health and charge.
  Charging restores charge on a live pack; a quarantined pack
  must be released by charging it back to a flyable charge or
  retiring it. Completing a sortie drains the recorded charge,
  logs one cycle, and retires the pack if it crosses the health
  floor or cycle ceiling;
* **weather** records wind, gust (never below the wind),
  visibility and temperature against a show and optionally one
  performance of its production. The latest record governs
  readiness;
* **checks** are the six pre-flight kinds -- airframe, battery,
  gps, geofence, comms and failsafe. Performance readiness
  requires the latest check of every kind for that performance to
  pass; a failing check drops an approved show;
* **incidents** walk ``open -> under_review -> resolved``. Open
  or under-review incidents on the show, or on a unit its
  sorties use, block approval; critical incidents drop an
  approved show; resolution needs a resolver who is not the
  reporter;
* **maintenance** walks ``scheduled -> in_progress -> done``
  with a cancelled branch. Starting a repair or motor service
  takes an active unit into ``maintenance``; finishing (or
  cancelling) the last in-progress job returns it to ``active``.
  Completed costs accumulate per unit and per kind in exact
  cents; estimates never count as spend. A unit with no completed
  inspection or calibration inside ``INSPECTION_INTERVAL_DAYS``
  (90) days is overdue, and overdue inspection blocks approval
  of any show using that unit;
* **hires** book a unit out and back. Overlapping live hires of
  one unit are refused, as are hires of maintenance or retired
  units. Returning a unit damaged auto-files a medium incident in
  the actor's name, sends the unit to maintenance and opens a
  repair job already in progress. Fees and deposits total in
  exact cents; units out past their return date surface in the
  digest;
* **flight completion** is a real cascade: completing a sortie
  (only on an approved show) adds its actual minutes to the
  aircraft and to the PIC, drains its battery and logs a cycle,
  and walks the show to ``flown`` when no planned sortie remains.
  Marking a show flown completes every remaining planned sortie
  at its planned duration and estimated drain in one transaction,
  refusing up front if any battery cannot cover its share.

Reports cover per-show readiness (blockers and warnings: licence
or inspection running out inside 30 days, batteries near their
floors, sorties near their caps, weather near its limits or not
yet recorded), per-performance readiness, the inspection report,
the battery report, flight-time totals per unit, pilot and show,
and a digest of fleet value, maintenance spend, open incidents,
expiring licences, overdue inspections, hires and battery health.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date, timedelta
from typing import Any

from cuelight import audit, people, productions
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

AIRCRAFT_CLASSES = ("micro", "light", "medium", "heavy")
LICENCE_CLASSES = AIRCRAFT_CLASSES
CLASS_RANK = {"micro": 1, "light": 2, "medium": 3, "heavy": 4}
# Inclusive maximum-takeoff-weight band in grams for each class.
CLASS_WEIGHT_G: dict[str, tuple[int, int]] = {
    "micro": (1, 249),
    "light": (250, 4_000),
    "medium": (4_001, 25_000),
    "heavy": (25_001, 150_000),
}
UNIT_STATUSES = ("active", "maintenance", "retired")
PILOT_STATUSES = ("active", "suspended", "expired")
SHOW_STATUSES = ("draft", "risk_assessed", "approved", "flown", "retired")
LIVE_SHOW_STATUSES = ("draft", "risk_assessed", "approved")
ZONE_KINDS = ("audience", "performer", "stage", "exclusion")
ZONE_MIN_AUDIENCE_DISTANCE_M = {"audience": 30, "performer": 15, "stage": 5, "exclusion": 0}
SORTIE_EFFECTS = ("formation", "light_painting", "reveal", "chase", "finale", "other")
SORTIE_STATUSES = ("planned", "flown", "cancelled")
BATTERY_STATUSES = ("available", "charging", "quarantined", "retired")
CHECK_KINDS = ("airframe", "battery", "gps", "geofence", "comms", "failsafe")
CHECK_RESULTS = ("pass", "fail")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
MAINTENANCE_KINDS = ("inspection", "calibration", "repair", "motor_service", "firmware")
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
UNIT_DOWN_KINDS = ("repair", "motor_service")
INSPECTION_KINDS = ("inspection", "calibration")
HIRE_STATUSES = ("booked", "out", "returned", "cancelled")
LIVE_HIRE_STATUSES = ("booked", "out")
HIRE_CONDITIONS = ("good", "worn", "damaged")

CONSUMPTION_PCT_PER_MIN_X10 = {"micro": 15, "light": 20, "medium": 25, "heavy": 30}
HIGH_SPEED_SURCHARGE_X10 = 5
BATTERY_RESERVE_PCT = 20
MIN_TAKEOFF_CHARGE_PCT = 50
MIN_BATTERY_HEALTH_PCT = 70
MAX_BATTERY_CYCLES = 500
WIND_LIMIT_KMH = {"micro": 20, "light": 30, "medium": 40, "heavy": 50}
GUST_HEADROOM_KMH = 15
VISIBILITY_MIN_M = {"micro": 1000, "light": 1000, "medium": 1000, "heavy": 1500}
WEATHER_MAX_AGE_HOURS = 6
INSPECTION_INTERVAL_DAYS = 90
WARNING_WINDOW_DAYS = 30
MAX_VALUE_CENTS = 100_000_000


# ------------------------------------------------------------------- model


def class_rank(aircraft_class: str) -> int:
    """Rank of an aircraft or licence class: micro 1 to heavy 4."""
    choice(aircraft_class, AIRCRAFT_CLASSES, "aircraft_class")
    return CLASS_RANK[aircraft_class]


def licence_covers(licence_class: str, aircraft_class: str) -> bool:
    """Whether a licence class may fly an aircraft class.

    The ranking rule is the whole of it: the licence rank must be
    at least the aircraft rank, so a medium licence covers micro,
    light and medium aircraft but never a heavy one.
    """
    return class_rank(licence_class) >= class_rank(aircraft_class)


def estimated_consumption_pct(
    aircraft_class: str, duration_minutes: int, speed_kmh: int, max_speed_kmh: int
) -> int:
    """Estimated battery drain of one sortie, whole percent, rounded up.

    Base drain per minute by class (tenths of a percent), plus the
    high-speed surcharge when the sortie flies above three quarters
    of the aircraft's maximum speed. The estimate can exceed 100
    for a plan no battery could fly; callers judge it against the
    pack in hand rather than clamping the arithmetic away.
    """
    choice(aircraft_class, AIRCRAFT_CLASSES, "aircraft_class")
    bounded_int(duration_minutes, "duration_minutes", minimum=1, maximum=120)
    bounded_int(speed_kmh, "speed_kmh", minimum=1, maximum=200)
    bounded_int(max_speed_kmh, "max_speed_kmh", minimum=1, maximum=200)
    rate_x10 = CONSUMPTION_PCT_PER_MIN_X10[aircraft_class]
    if speed_kmh * 4 > max_speed_kmh * 3:
        rate_x10 += HIGH_SPEED_SURCHARGE_X10
    return math.ceil(duration_minutes * rate_x10 / 10)


def weather_limits(aircraft_class: str) -> dict[str, int]:
    """House weather minima for one aircraft class."""
    choice(aircraft_class, AIRCRAFT_CLASSES, "aircraft_class")
    wind = WIND_LIMIT_KMH[aircraft_class]
    return {
        "wind_limit_kmh": wind,
        "gust_limit_kmh": wind + GUST_HEADROOM_KMH,
        "visibility_min_m": VISIBILITY_MIN_M[aircraft_class],
    }


def weather_within_limits(
    aircraft_class: str, wind_kmh: int, gust_kmh: int, visibility_m: int
) -> bool:
    """Whether one weather reading is inside the minima for a class."""
    limits = weather_limits(aircraft_class)
    return (
        wind_kmh <= limits["wind_limit_kmh"]
        and gust_kmh <= limits["gust_limit_kmh"]
        and visibility_m >= limits["visibility_min_m"]
    )


def flight_hours_x10(flight_minutes: int) -> int:
    """Flight minutes as tenths of an hour, rounded half up, exact."""
    bounded_int(flight_minutes, "flight_minutes", minimum=0, maximum=100_000_000)
    return (flight_minutes * 10 + 30) // 60


# ---------------------------------------------------------------- fetchers


def _unit_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM drone_units WHERE code = ?",
        (clean_code(code, "unit code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone unit {code} not found", code="drone_unit_not_found")
    return dict(row)


def _pilot_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM drone_pilots p"
        " JOIN people pe ON pe.id = p.person_id WHERE p.code = ?",
        (clean_code(code, "pilot code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone pilot {code} not found", code="drone_pilot_not_found")
    return _pilot_view(dict(row))


def _pilot_for_person(conn: sqlite3.Connection, person_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT p.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM drone_pilots p"
        " JOIN people pe ON pe.id = p.person_id WHERE p.person_id = ?",
        (person_id,),
    ).fetchone()
    return _pilot_view(dict(row)) if row is not None else None


def _show_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, pr.status AS production_status,"
        " pic.code AS pic_code, pic.name AS pic_name FROM drone_shows s"
        " JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people pic ON pic.id = s.pic_person_id WHERE s.code = ?",
        (clean_code(code, "show code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone show {code} not found", code="drone_show_not_found")
    return dict(row)


def _zone_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT z.*, s.code AS show_code FROM drone_zones z"
        " JOIN drone_shows s ON s.id = z.show_id WHERE z.code = ?",
        (clean_code(code, "zone code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone zone {code} not found", code="drone_zone_not_found")
    return dict(row)


def _battery_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM drone_batteries WHERE code = ?",
        (clean_code(code, "battery code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone battery {code} not found", code="drone_battery_not_found")
    return _battery_view(conn, dict(row))


def _sortie_record(conn: sqlite3.Connection, sortie_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, s.code AS show_code, u.code AS unit_code,"
        " u.aircraft_class AS unit_class, u.max_speed_kmh AS unit_max_speed_kmh,"
        " u.max_altitude_m AS unit_max_altitude_m, u.status AS unit_status,"
        " b.code AS battery_code, z.code AS zone_code, z.kind AS zone_kind,"
        " z.max_altitude_m AS zone_max_altitude_m,"
        " z.min_audience_distance_m AS zone_min_audience_distance_m"
        " FROM drone_sorties t"
        " JOIN drone_shows s ON s.id = t.show_id"
        " JOIN drone_units u ON u.id = t.unit_id"
        " JOIN drone_batteries b ON b.id = t.battery_id"
        " JOIN drone_zones z ON z.id = t.zone_id WHERE t.id = ?",
        (sortie_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone sortie #{sortie_id} not found", code="drone_sortie_not_found")
    return _sortie_view(dict(row))


def _weather_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, s.code AS show_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM drone_weather w"
        " JOIN drone_shows s ON s.id = w.show_id"
        " LEFT JOIN performances pf ON pf.id = w.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE w.code = ?",
        (clean_code(code, "weather code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone weather {code} not found", code="drone_weather_not_found")
    return dict(row)


def _check_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, s.code AS show_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM drone_checks k"
        " JOIN drone_shows s ON s.id = k.show_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE k.code = ?",
        (clean_code(code, "check code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone check {code} not found", code="drone_check_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, s.code AS show_code, u.code AS unit_code"
        " FROM drone_incidents i"
        " LEFT JOIN drone_shows s ON s.id = i.show_id"
        " LEFT JOIN drone_units u ON u.id = i.unit_id WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone incident {code} not found", code="drone_incident_not_found")
    return dict(row)


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, u.code AS unit_code, u.status AS unit_status"
        " FROM drone_maintenance m JOIN drone_units u ON u.id = m.unit_id"
        " WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"drone maintenance {code} not found", code="drone_maintenance_not_found"
        )
    return dict(row)


def _hire_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, u.code AS unit_code, u.status AS unit_status"
        " FROM drone_hires h JOIN drone_units u ON u.id = h.unit_id"
        " WHERE h.code = ?",
        (clean_code(code, "hire code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"drone hire {code} not found", code="drone_hire_not_found")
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


def _active_person(conn: sqlite3.Connection, code: str, role: str) -> dict[str, Any]:
    person = people.get_person(conn, code)
    if person["status"] != "active":
        raise StateError(f"{role} {person['code']} is inactive", code="person_inactive")
    return dict(person)


def _refuse_retired_show(show: dict[str, Any], what: str) -> None:
    if show["status"] == "retired":
        raise StateError(
            f"drone show {show['code']} is retired; no new {what}", code="drone_show_retired"
        )
    if show["status"] == "flown":
        raise StateError(
            f"drone show {show['code']} has flown; no new {what}", code="drone_show_flown"
        )


def _refuse_frozen_show(show: dict[str, Any], what: str) -> None:
    """Approved shows are frozen; flown and retired shows take nothing."""
    _refuse_retired_show(show, what)
    if show["status"] == "approved":
        raise StateError(
            f"drone show {show['code']} is approved and frozen; no new {what}",
            code="drone_show_approved",
        )


def _drop_approved_show(
    conn: sqlite3.Connection, actor: str, show: dict[str, Any], reason: str
) -> bool:
    """Drop an approved show back to risk_assessed; call inside mutate."""
    if show["status"] != "approved":
        return False
    conn.execute(
        "UPDATE drone_shows SET status = 'risk_assessed', approved_by = '' WHERE id = ?",
        (show["id"],),
    )
    audit.record(
        conn,
        actor,
        "drones.show_unapproved",
        "drone_show",
        int(show["id"]),
        {"code": show["code"], "reason": reason, "was_approved_by": show["approved_by"]},
    )
    return True


_EXISTS_CODES = {
    "drone_units": "drone_unit_exists",
    "drone_pilots": "drone_pilot_exists",
    "drone_shows": "drone_show_exists",
    "drone_zones": "drone_zone_exists",
    "drone_batteries": "drone_battery_exists",
    "drone_weather": "drone_weather_exists",
    "drone_checks": "drone_check_exists",
    "drone_incidents": "drone_incident_exists",
    "drone_maintenance": "drone_maintenance_exists",
    "drone_hires": "drone_hire_exists",
}


def _unique_code(conn: sqlite3.Connection, table: str, code: str, label: str) -> None:
    # ``table`` is always one of this module's own literals.
    if conn.execute(f"SELECT id FROM {table} WHERE code = ?", (code,)).fetchone():
        raise ConflictError(f"{label} {code} already exists", code=_EXISTS_CODES[table])


# -------------------------------------------------------------------- units


def _maintenance_totals(conn: sqlite3.Connection, unit_id: int) -> tuple[int, dict[str, int]]:
    """Completed maintenance spend, total and per kind, exact cents."""
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    rows = conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM drone_maintenance WHERE unit_id = ? AND status = 'done'"
        " GROUP BY kind",
        (unit_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def _last_inspection_on(conn: sqlite3.Connection, unit_id: int) -> date | None:
    row = conn.execute(
        "SELECT MAX(completed_on) AS last_on FROM drone_maintenance"
        " WHERE unit_id = ? AND kind IN ('inspection', 'calibration')"
        " AND status = 'done'",
        (unit_id,),
    ).fetchone()
    if row is None or row["last_on"] is None:
        return None
    return parse_date(str(row["last_on"]), "completed_on")


def inspection_due_on(conn: sqlite3.Connection, unit_id: int) -> date | None:
    """Date the current inspection/calibration runs out, if ever done."""
    last = _last_inspection_on(conn, unit_id)
    if last is None:
        return None
    return last + timedelta(days=INSPECTION_INTERVAL_DAYS)


def _unit_view(conn: sqlite3.Connection, unit: dict[str, Any]) -> dict[str, Any]:
    view = dict(unit)
    view["flight_hours_x10"] = flight_hours_x10(int(view["flight_minutes"]))
    total, by_kind = _maintenance_totals(conn, int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    last = _last_inspection_on(conn, int(view["id"]))
    due = inspection_due_on(conn, int(view["id"]))
    view["last_inspection_on"] = last.isoformat() if last is not None else None
    view["inspection_due_on"] = due.isoformat() if due is not None else None
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM drone_incidents WHERE unit_id = ?"
        " AND status IN ('open', 'under_review')",
        (view["id"],),
    ).fetchone()
    view["open_incident_count"] = int(row["n"])
    row = conn.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(flown_minutes), 0) AS minutes"
        " FROM drone_sorties WHERE unit_id = ? AND status = 'flown'",
        (view["id"],),
    ).fetchone()
    view["flown_sortie_count"] = int(row["n"])
    view["logged_sortie_minutes"] = int(row["minutes"])
    return view


def add_unit(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    serial: str,
    aircraft_class: str,
    max_takeoff_weight_g: int,
    max_speed_kmh: int,
    max_altitude_m: int,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one aircraft, active and ready to fly or hire.

    The class must match the takeoff weight band for that class,
    and the serial is unique across the fleet: two airframes
    sharing a serial is a paperwork error, not a fleet.
    """
    actor = require_actor(actor)
    unit_code = clean_code(code, "unit code")
    choice(aircraft_class, AIRCRAFT_CLASSES, "aircraft_class")
    bounded_int(max_takeoff_weight_g, "max_takeoff_weight_g", minimum=1, maximum=150_000)
    bounded_int(max_speed_kmh, "max_speed_kmh", minimum=1, maximum=200)
    bounded_int(max_altitude_m, "max_altitude_m", minimum=1, maximum=500)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    low, high = CLASS_WEIGHT_G[aircraft_class]
    if not low <= max_takeoff_weight_g <= high:
        raise ValidationError(
            f"max_takeoff_weight_g {max_takeoff_weight_g} is outside the"
            f" {aircraft_class} band {low}..{high} g",
            code="aircraft_class_weight",
        )
    serial_text = clean_text(serial, "serial", max_length=120)
    with mutate(conn):
        _unique_code(conn, "drone_units", unit_code, "drone unit")
        clash = conn.execute(
            "SELECT code FROM drone_units WHERE serial = ?", (serial_text,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"serial {serial_text} already belongs to unit {clash['code']}",
                code="drone_unit_serial_exists",
            )
        cursor = conn.execute(
            "INSERT INTO drone_units (code, name, serial, aircraft_class,"
            " max_takeoff_weight_g, max_speed_kmh, max_altitude_m,"
            " purchase_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit_code,
                clean_text(name, "name"),
                serial_text,
                aircraft_class,
                max_takeoff_weight_g,
                max_speed_kmh,
                max_altitude_m,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.unit_add",
            "drone_unit",
            int(cursor.lastrowid or 0),
            {"code": unit_code, "serial": serial_text, "aircraft_class": aircraft_class},
        )
    return get_unit(conn, unit_code)


def get_unit(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One aircraft with flight time, spend and inspection state."""
    return _unit_view(conn, _unit_record(conn, code))


def list_units(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    aircraft_class: str | None = None,
) -> list[dict[str, Any]]:
    """Aircraft by code, optionally filtered."""
    if status is not None:
        choice(status, UNIT_STATUSES, "status")
    if aircraft_class is not None:
        choice(aircraft_class, AIRCRAFT_CLASSES, "aircraft_class")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if aircraft_class is not None:
        clauses.append("aircraft_class = ?")
        params.append(aircraft_class)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM drone_units {where} ORDER BY code", params).fetchall()
    return [get_unit(conn, str(row["code"])) for row in rows]


def retire_unit(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire an aircraft; retirement is terminal.

    A unit out on hire or with maintenance in progress cannot be
    retired from under the people holding it: bring it home and
    finish or cancel the work first.
    """
    actor = require_actor(actor)
    unit = _unit_record(conn, code)
    if unit["status"] == "retired":
        raise StateError(f"drone unit {unit['code']} is already retired", code="no_change")
    out = conn.execute(
        "SELECT code FROM drone_hires WHERE unit_id = ? AND status = 'out' ORDER BY code",
        (unit["id"],),
    ).fetchone()
    if out is not None:
        raise StateError(
            f"drone unit {unit['code']} is out on hire {out['code']}",
            code="drone_unit_on_hire",
        )
    working = conn.execute(
        "SELECT code FROM drone_maintenance WHERE unit_id = ?"
        " AND status = 'in_progress' ORDER BY code",
        (unit["id"],),
    ).fetchone()
    if working is not None:
        raise StateError(
            f"drone unit {unit['code']} has maintenance {working['code']} in progress",
            code="drone_unit_in_maintenance",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_units SET status = 'retired' WHERE id = ?", (unit["id"],))
        audit.record(
            conn,
            actor,
            "drones.unit_retire",
            "drone_unit",
            int(unit["id"]),
            {"code": unit["code"], "from": unit["status"]},
        )
    return get_unit(conn, code)


# ------------------------------------------------------------------- pilots


def _pilot_view(view: dict[str, Any]) -> dict[str, Any]:
    view["flight_hours_x10"] = flight_hours_x10(int(view["flight_minutes"]))
    view["licence_rank"] = CLASS_RANK[str(view["licence_class"])]
    return view


def _licence_state(pilot: dict[str, Any], as_of: date) -> str:
    """``current``, ``suspended``, ``expired`` or ``not_yet_valid``."""
    if pilot["status"] == "suspended":
        return "suspended"
    if pilot["status"] == "expired" or parse_date(str(pilot["expires_on"])) < as_of:
        return "expired"
    if parse_date(str(pilot["certified_on"])) > as_of:
        return "not_yet_valid"
    return "current"


def add_pilot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    licence_class: str,
    certified_on: str,
    expires_on: str,
    licence_number: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Licence one active person to fly up to a stated class.

    One licence record per person: upgrading a class or renewing
    after expiry is a new record only once the old one is gone
    from the books, so the history never forks.
    """
    actor = require_actor(actor)
    pilot_code = clean_code(code, "pilot code")
    choice(licence_class, LICENCE_CLASSES, "licence_class")
    certified = parse_date(certified_on, "certified_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= certified:
        raise ValidationError("expires_on must be after certified_on", code="licence_window")
    person = _active_person(conn, person_code, "pilot")
    with mutate(conn):
        _unique_code(conn, "drone_pilots", pilot_code, "drone pilot")
        clash = conn.execute(
            "SELECT code FROM drone_pilots WHERE person_id = ?", (person["id"],)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds a pilot licence ({clash['code']})",
                code="drone_pilot_exists",
            )
        cursor = conn.execute(
            "INSERT INTO drone_pilots (code, person_id, licence_class,"
            " licence_number, certified_on, expires_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                pilot_code,
                person["id"],
                licence_class,
                clean_text(licence_number, "licence_number", max_length=120, allow_empty=True),
                certified.isoformat(),
                expires.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.pilot_add",
            "drone_pilot",
            int(cursor.lastrowid or 0),
            {"code": pilot_code, "person": person["code"], "licence_class": licence_class},
        )
    return get_pilot(conn, pilot_code)


def get_pilot(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One licence with its person and logged flight time resolved."""
    pilot = _pilot_record(conn, code)
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM drone_shows WHERE pic_person_id = ?",
        (pilot["person_id"],),
    ).fetchone()
    pilot["pic_show_count"] = int(row["n"])
    return pilot


def list_pilots(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    licence_class: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Licences by code, optionally filtered."""
    if licence_class is not None:
        choice(licence_class, LICENCE_CLASSES, "licence_class")
    if status is not None:
        choice(status, PILOT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("p.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if licence_class is not None:
        clauses.append("p.licence_class = ?")
        params.append(licence_class)
    if status is not None:
        clauses.append("p.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT p.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM drone_pilots p"
        f" JOIN people pe ON pe.id = p.person_id {where} ORDER BY p.code",
        params,
    ).fetchall()
    return [_pilot_view(dict(row)) for row in rows]


def suspend_pilot(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Suspend a licence at once; it counts for nothing."""
    actor = require_actor(actor)
    pilot = _pilot_record(conn, code)
    if pilot["status"] == "suspended":
        raise StateError(f"drone pilot {pilot['code']} is already suspended", code="no_change")
    if pilot["status"] == "expired":
        raise StateError(f"drone pilot {pilot['code']} is expired", code="drone_pilot_expired")
    with mutate(conn):
        conn.execute("UPDATE drone_pilots SET status = 'suspended' WHERE id = ?", (pilot["id"],))
        audit.record(
            conn,
            actor,
            "drones.pilot_suspend",
            "drone_pilot",
            int(pilot["id"]),
            {"code": pilot["code"], "person": pilot["person_code"]},
        )
    return get_pilot(conn, code)


def reactivate_pilot(
    conn: sqlite3.Connection, actor: str, code: str, *, as_of: str
) -> dict[str, Any]:
    """Reactivate a suspended licence still inside its window.

    A licence whose window has closed is marked ``expired``
    instead of revived: relicensing is a new record, not a status
    flip.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    pilot = _pilot_record(conn, code)
    if pilot["status"] == "active" and _licence_state(pilot, day) == "current":
        raise StateError(f"drone pilot {pilot['code']} is already active", code="no_change")
    if parse_date(str(pilot["expires_on"])) < day:
        with mutate(conn):
            conn.execute("UPDATE drone_pilots SET status = 'expired' WHERE id = ?", (pilot["id"],))
            audit.record(
                conn,
                actor,
                "drones.pilot_expire",
                "drone_pilot",
                int(pilot["id"]),
                {"code": pilot["code"], "as_of": day.isoformat()},
            )
        raise StateError(
            f"drone pilot {pilot['code']} expired {pilot['expires_on']};"
            " relicensing is a new record",
            code="drone_pilot_expired",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_pilots SET status = 'active' WHERE id = ?", (pilot["id"],))
        audit.record(
            conn,
            actor,
            "drones.pilot_reactivate",
            "drone_pilot",
            int(pilot["id"]),
            {"code": pilot["code"], "as_of": day.isoformat()},
        )
    return get_pilot(conn, code)


# ---------------------------------------------------------------- batteries


def _battery_retirement_due(battery: dict[str, Any]) -> bool:
    return (
        int(battery["health_pct"]) < MIN_BATTERY_HEALTH_PCT
        or int(battery["cycles"]) >= MAX_BATTERY_CYCLES
    )


def _battery_view(conn: sqlite3.Connection, battery: dict[str, Any]) -> dict[str, Any]:
    view = dict(battery)
    view["retirement_due"] = _battery_retirement_due(view)
    view["usable"] = (
        view["status"] == "available"
        and not view["retirement_due"]
        and int(view["charge_pct"]) >= MIN_TAKEOFF_CHARGE_PCT
    )
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM drone_sorties WHERE battery_id = ?" " AND status = 'planned'",
        (view["id"],),
    ).fetchone()
    view["planned_sortie_count"] = int(row["n"])
    return view


def add_battery(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    serial: str,
    cycles: int = 0,
    health_pct: int = 100,
    charge_pct: int = 100,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one battery pack.

    A pack arriving already past its health floor or cycle ceiling
    is registered ``retired``: it is on the books so its serial
    cannot be reused, but it will never fly.
    """
    actor = require_actor(actor)
    battery_code = clean_code(code, "battery code")
    bounded_int(cycles, "cycles", minimum=0, maximum=100_000)
    bounded_int(health_pct, "health_pct", minimum=0, maximum=100)
    bounded_int(charge_pct, "charge_pct", minimum=0, maximum=100)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    serial_text = clean_text(serial, "serial", max_length=120)
    status = (
        "retired"
        if health_pct < MIN_BATTERY_HEALTH_PCT or cycles >= MAX_BATTERY_CYCLES
        else "available"
    )
    with mutate(conn):
        _unique_code(conn, "drone_batteries", battery_code, "drone battery")
        clash = conn.execute(
            "SELECT code FROM drone_batteries WHERE serial = ?", (serial_text,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"serial {serial_text} already belongs to battery {clash['code']}",
                code="drone_battery_serial_exists",
            )
        cursor = conn.execute(
            "INSERT INTO drone_batteries (code, serial, cycles, health_pct,"
            " charge_pct, status, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                battery_code,
                serial_text,
                cycles,
                health_pct,
                charge_pct,
                status,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.battery_add",
            "drone_battery",
            int(cursor.lastrowid or 0),
            {"code": battery_code, "serial": serial_text, "status": status},
        )
    return get_battery(conn, battery_code)


def get_battery(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One battery pack with retirement and usability state."""
    return _battery_record(conn, code)


def list_batteries(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Battery packs by code, optionally filtered by status."""
    if status is not None:
        choice(status, BATTERY_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM drone_batteries {where} ORDER BY code", params
    ).fetchall()
    return [get_battery(conn, str(row["code"])) for row in rows]


def charge_battery(
    conn: sqlite3.Connection, actor: str, code: str, *, charge_pct: int
) -> dict[str, Any]:
    """Charge a pack to a stated charge and return it to service.

    Charging is also how a quarantined or charging pack comes
    back: the recorded charge is the evidence. A retired pack
    stays retired however full it is, and charging to the charge
    already recorded is no change at all.
    """
    actor = require_actor(actor)
    bounded_int(charge_pct, "charge_pct", minimum=0, maximum=100)
    battery = _battery_record(conn, code)
    if battery["status"] == "retired":
        raise StateError(
            f"drone battery {battery['code']} is retired", code="drone_battery_retired"
        )
    if int(battery["charge_pct"]) == charge_pct and battery["status"] == "available":
        raise StateError(
            f"drone battery {battery['code']} is already at {charge_pct}%", code="no_change"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_batteries SET charge_pct = ?, status = 'available' WHERE id = ?",
            (charge_pct, battery["id"]),
        )
        audit.record(
            conn,
            actor,
            "drones.battery_charge",
            "drone_battery",
            int(battery["id"]),
            {
                "code": battery["code"],
                "from_pct": battery["charge_pct"],
                "to_pct": charge_pct,
                "was_status": battery["status"],
            },
        )
    return get_battery(conn, code)


def quarantine_battery(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Quarantine a pack: swelling, damage or doubt takes it out.

    A quarantined pack takes no sorties and blocks any show whose
    sorties name it until it is charged back into service (the
    inspection that clears it) or retired.
    """
    actor = require_actor(actor)
    battery = _battery_record(conn, code)
    if battery["status"] == "quarantined":
        raise StateError(
            f"drone battery {battery['code']} is already quarantined", code="no_change"
        )
    if battery["status"] == "retired":
        raise StateError(
            f"drone battery {battery['code']} is retired", code="drone_battery_retired"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_batteries SET status = 'quarantined' WHERE id = ?", (battery["id"],)
        )
        audit.record(
            conn,
            actor,
            "drones.battery_quarantine",
            "drone_battery",
            int(battery["id"]),
            {"code": battery["code"], "was_status": battery["status"]},
        )
    return get_battery(conn, code)


def retire_battery(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a battery pack; retirement is terminal."""
    actor = require_actor(actor)
    battery = _battery_record(conn, code)
    if battery["status"] == "retired":
        raise StateError(f"drone battery {battery['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute("UPDATE drone_batteries SET status = 'retired' WHERE id = ?", (battery["id"],))
        audit.record(
            conn,
            actor,
            "drones.battery_retire",
            "drone_battery",
            int(battery["id"]),
            {"code": battery["code"], "cycles": battery["cycles"]},
        )
    return get_battery(conn, code)


# -------------------------------------------------------------------- shows


def _show_aircraft_classes(conn: sqlite3.Connection, show_id: int) -> list[str]:
    """Distinct aircraft classes a show's live sorties fly, by rank."""
    rows = conn.execute(
        "SELECT DISTINCT u.aircraft_class AS cls FROM drone_sorties t"
        " JOIN drone_units u ON u.id = t.unit_id"
        " WHERE t.show_id = ? AND t.status <> 'cancelled'",
        (show_id,),
    ).fetchall()
    return sorted((str(row["cls"]) for row in rows), key=lambda cls: CLASS_RANK[cls])


def _pic_blockers(
    conn: sqlite3.Connection, show: dict[str, Any], as_of: date
) -> list[dict[str, str]]:
    """Why the show's PIC does not currently count, if they do not."""
    if show["pic_person_id"] is None:
        return [{"code": "no_pic", "message": "no pilot in command assigned"}]
    pilot = _pilot_for_person(conn, int(show["pic_person_id"]))
    if pilot is None:
        return [
            {
                "code": "pic_unlicensed",
                "message": f"PIC {show['pic_code']} holds no pilot licence",
            }
        ]
    state = _licence_state(pilot, as_of)
    if state != "current":
        return [
            {
                "code": f"pic_{state}",
                "message": (
                    f"PIC {pilot['person_code']} licence is {state}"
                    f" (expires {pilot['expires_on']})"
                ),
            }
        ]
    if pilot["person_status"] != "active":
        return [{"code": "pic_inactive", "message": f"PIC {pilot['person_code']} is inactive"}]
    blockers: list[dict[str, str]] = []
    for cls in _show_aircraft_classes(conn, int(show["id"])):
        if not licence_covers(str(pilot["licence_class"]), cls):
            blockers.append(
                {
                    "code": "pic_licence_class",
                    "message": (
                        f"PIC {pilot['person_code']} holds a {pilot['licence_class']}"
                        f" licence, which does not cover {cls} aircraft"
                    ),
                }
            )
    return blockers


def add_show(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    pic_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Open a drone show (flight plan) in draft for one production."""
    actor = require_actor(actor)
    show_code = clean_code(code, "show code")
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    pic_id: int | None = None
    pic_label: str | None = None
    if pic_code is not None:
        pic = _active_person(conn, pic_code, "PIC")
        pic_id = int(pic["id"])
        pic_label = str(pic["code"])
    with mutate(conn):
        _unique_code(conn, "drone_shows", show_code, "drone show")
        cursor = conn.execute(
            "INSERT INTO drone_shows (code, production_id, title, pic_person_id, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                show_code,
                production["id"],
                clean_text(title, "title"),
                pic_id,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.show_add",
            "drone_show",
            int(cursor.lastrowid or 0),
            {"code": show_code, "production": production["code"], "pic": pic_label},
        )
    return get_show(conn, show_code)


def get_show(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One show with its sorties, zones and flight-time totals."""
    show = _show_record(conn, code)
    show["sorties"] = list_sorties(conn, show_code=str(show["code"]))
    show["zones"] = list_zones(conn, show_code=str(show["code"]))
    show["sortie_count"] = len([t for t in show["sorties"] if t["status"] != "cancelled"])
    show["zone_count"] = len(show["zones"])
    show["planned_minutes"] = sum(
        int(t["duration_minutes"]) for t in show["sorties"] if t["status"] == "planned"
    )
    show["flown_minutes"] = sum(
        int(t["flown_minutes"] or 0) for t in show["sorties"] if t["status"] == "flown"
    )
    show["aircraft_classes"] = _show_aircraft_classes(conn, int(show["id"]))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM drone_incidents WHERE show_id = ?"
        " AND status IN ('open', 'under_review')",
        (show["id"],),
    ).fetchone()
    show["open_incident_count"] = int(row["n"])
    return show


def list_shows(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Shows by code, optionally filtered."""
    if status is not None:
        choice(status, SHOW_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM drone_shows {where} ORDER BY code", params).fetchall()
    return [get_show(conn, str(row["code"])) for row in rows]


def set_show_pic(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    person_code: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Name the show's pilot in command.

    The person must hold a pilot licence covering every aircraft
    class already in the show; with ``as_of`` the licence must
    also be current on that date. Assessment, approval and
    readiness re-check currency on their own dates either way. An
    approved show's PIC cannot be swapped under its approval.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of") if as_of is not None else None
    show = _show_record(conn, code)
    _refuse_frozen_show(show, "PIC changes")
    person = _active_person(conn, person_code, "PIC")
    pilot = _pilot_for_person(conn, int(person["id"]))
    if pilot is None:
        raise StateError(f"{person['code']} holds no pilot licence", code="pic_unlicensed")
    if day is not None:
        state = _licence_state(pilot, day)
        if state != "current":
            raise StateError(
                f"PIC {person['code']} licence is {state} on {day.isoformat()}"
                f" (expires {pilot['expires_on']})",
                code=f"pic_{state}",
            )
    for cls in _show_aircraft_classes(conn, int(show["id"])):
        if not licence_covers(str(pilot["licence_class"]), cls):
            raise StateError(
                f"PIC {person['code']} holds a {pilot['licence_class']} licence,"
                f" which does not cover {cls} aircraft in {show['code']}",
                code="pic_licence_class",
            )
    if show["pic_person_id"] == person["id"]:
        raise StateError(f"{person['code']} is already PIC of {show['code']}", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE drone_shows SET pic_person_id = ? WHERE id = ?",
            (person["id"], show["id"]),
        )
        audit.record(
            conn,
            actor,
            "drones.show_pic",
            "drone_show",
            int(show["id"]),
            {"code": show["code"], "pic": person["code"], "was": show["pic_code"]},
        )
    return get_show(conn, code)


def assess_show(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Move a draft show to risk_assessed, prerequisites enforced.

    The PIC must be licensed, current on ``as_of`` and licensed
    for every aircraft class in the show, and the show must have
    at least one sortie and one zone to assess. A show dropped
    back to ``risk_assessed`` by later evidence is already
    assessed; it goes through approval again, not assessment.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    show = _show_record(conn, code)
    if show["status"] == "risk_assessed":
        raise StateError(f"drone show {show['code']} is already risk assessed", code="no_change")
    _refuse_frozen_show(show, "assessment")
    blockers = _pic_blockers(conn, show, day)
    sorties = [
        t for t in list_sorties(conn, show_code=str(show["code"])) if t["status"] != "cancelled"
    ]
    zones = list_zones(conn, show_code=str(show["code"]))
    if not sorties:
        blockers.append({"code": "no_sorties", "message": "no sorties to assess"})
    if not zones:
        blockers.append({"code": "no_zones", "message": "no zones to assess"})
    if blockers:
        reasons = "; ".join(blocker["message"] for blocker in blockers)
        raise StateError(
            f"drone show {show['code']} cannot be risk assessed: {reasons}",
            code="drone_show_not_assessable",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_shows SET status = 'risk_assessed' WHERE id = ?", (show["id"],))
        audit.record(
            conn,
            actor,
            "drones.show_assess",
            "drone_show",
            int(show["id"]),
            {"code": show["code"], "as_of": day.isoformat(), "pic": show["pic_code"]},
        )
    return get_show(conn, code)


def approve_show(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    as_of: str,
    approver: str | None = None,
) -> dict[str, Any]:
    """Approve a risk-assessed show through the readiness gate.

    The gate is exactly :func:`readiness` on ``as_of``: no
    blockers, or no approval. The approver (the actor unless named
    otherwise) must not be the PIC -- the person who will fly the
    show does not sign it off.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    signer = clean_text(approver, "approver") if approver is not None else actor
    show = _show_record(conn, code)
    if show["status"] == "approved":
        raise StateError(f"drone show {show['code']} is already approved", code="no_change")
    if show["status"] != "risk_assessed":
        raise StateError(
            f"drone show {show['code']} is {show['status']};"
            " only a risk-assessed show can be approved",
            code="drone_show_not_assessed",
        )
    if show["pic_name"] is not None and signer.casefold() == str(show["pic_name"]).casefold():
        raise StateError(
            f"approver {signer} is the PIC of {show['code']}; approval needs a second person",
            code="approver_is_pic",
        )
    report = readiness(conn, str(show["code"]), as_of=day.isoformat())
    if report["blockers"]:
        reasons = "; ".join(blocker["message"] for blocker in report["blockers"])
        raise StateError(
            f"drone show {show['code']} is not ready to approve: {reasons}",
            code="drone_show_not_ready",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_shows SET status = 'approved', approved_by = ? WHERE id = ?",
            (signer, show["id"]),
        )
        audit.record(
            conn,
            actor,
            "drones.show_approve",
            "drone_show",
            int(show["id"]),
            {"code": show["code"], "as_of": day.isoformat(), "approved_by": signer},
        )
    return get_show(conn, code)


def retire_show(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a show from any live state; retirement is terminal.

    A flown show is history and cannot be retired away.
    """
    actor = require_actor(actor)
    show = _show_record(conn, code)
    if show["status"] == "retired":
        raise StateError(f"drone show {show['code']} is already retired", code="no_change")
    if show["status"] == "flown":
        raise StateError(f"drone show {show['code']} has flown", code="drone_show_flown")
    with mutate(conn):
        conn.execute(
            "UPDATE drone_shows SET status = 'retired', approved_by = '' WHERE id = ?",
            (show["id"],),
        )
        audit.record(
            conn,
            actor,
            "drones.show_retire",
            "drone_show",
            int(show["id"]),
            {"code": show["code"], "from": show["status"]},
        )
    return get_show(conn, code)


# -------------------------------------------------------------------- zones


def add_zone(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_code: str,
    name: str,
    kind: str,
    max_altitude_m: int,
    min_audience_distance_m: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Name one geofence zone of a show.

    The zone caps altitude and floors the distance from the
    audience. House minimum audience distances apply by kind
    (audience 30 m, performer 15 m, stage 5 m); an exclusion zone
    must cap altitude at zero, because nothing flies there.
    """
    actor = require_actor(actor)
    zone_code = clean_code(code, "zone code")
    choice(kind, ZONE_KINDS, "kind")
    bounded_int(max_altitude_m, "max_altitude_m", minimum=0, maximum=500)
    bounded_int(min_audience_distance_m, "min_audience_distance_m", minimum=0, maximum=10_000)
    if kind == "exclusion" and max_altitude_m != 0:
        raise ValidationError(
            "an exclusion zone must cap altitude at 0 m", code="exclusion_altitude"
        )
    if kind != "exclusion" and max_altitude_m == 0:
        raise ValidationError(f"a {kind} zone must allow some altitude", code="zone_altitude")
    floor = ZONE_MIN_AUDIENCE_DISTANCE_M[kind]
    if min_audience_distance_m < floor:
        raise ValidationError(
            f"a {kind} zone keeps at least {floor} m from the audience;"
            f" {min_audience_distance_m} m is inside the house minimum",
            code="zone_audience_distance",
        )
    show = _show_record(conn, show_code)
    _refuse_frozen_show(show, "zones")
    with mutate(conn):
        _unique_code(conn, "drone_zones", zone_code, "drone zone")
        cursor = conn.execute(
            "INSERT INTO drone_zones (code, show_id, name, kind, max_altitude_m,"
            " min_audience_distance_m, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                zone_code,
                show["id"],
                clean_text(name, "name"),
                kind,
                max_altitude_m,
                min_audience_distance_m,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.zone_add",
            "drone_zone",
            int(cursor.lastrowid or 0),
            {"code": zone_code, "show": show["code"], "kind": kind},
        )
    return _zone_record(conn, zone_code)


def list_zones(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Zones by show and code, optionally filtered."""
    if kind is not None:
        choice(kind, ZONE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("z.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if kind is not None:
        clauses.append("z.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT z.*, s.code AS show_code FROM drone_zones z"
        f" JOIN drone_shows s ON s.id = z.show_id {where}"
        " ORDER BY s.code, z.kind, z.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


# ------------------------------------------------------------------ sorties


def _sortie_view(view: dict[str, Any]) -> dict[str, Any]:
    view["altitude_cap_m"] = min(int(view["unit_max_altitude_m"]), int(view["zone_max_altitude_m"]))
    view["estimated_consumption_pct"] = estimated_consumption_pct(
        str(view["unit_class"]),
        int(view["duration_minutes"]),
        int(view["speed_kmh"]),
        int(view["unit_max_speed_kmh"]),
    )
    return view


def _planned_battery_drain(conn: sqlite3.Connection, show_id: int, battery_id: int) -> int:
    """Cumulative estimated drain of a battery's planned sorties in a show."""
    rows = conn.execute(
        "SELECT t.duration_minutes, t.speed_kmh, u.aircraft_class,"
        " u.max_speed_kmh FROM drone_sorties t"
        " JOIN drone_units u ON u.id = t.unit_id"
        " WHERE t.show_id = ? AND t.battery_id = ? AND t.status = 'planned'",
        (show_id, battery_id),
    ).fetchall()
    return sum(
        estimated_consumption_pct(
            str(row["aircraft_class"]),
            int(row["duration_minutes"]),
            int(row["speed_kmh"]),
            int(row["max_speed_kmh"]),
        )
        for row in rows
    )


def _battery_flight_refusal(battery: dict[str, Any]) -> str | None:
    """Why a battery may not fly at all, if it may not."""
    if battery["status"] != "available":
        return f"battery {battery['code']} is {battery['status']}"
    if int(battery["health_pct"]) < MIN_BATTERY_HEALTH_PCT:
        return (
            f"battery {battery['code']} health {battery['health_pct']}% is below"
            f" the {MIN_BATTERY_HEALTH_PCT}% floor"
        )
    if int(battery["cycles"]) >= MAX_BATTERY_CYCLES:
        return (
            f"battery {battery['code']} has {battery['cycles']} cycles, at the"
            f" {MAX_BATTERY_CYCLES} ceiling"
        )
    if int(battery["charge_pct"]) < MIN_TAKEOFF_CHARGE_PCT:
        return (
            f"battery {battery['code']} charge {battery['charge_pct']}% is below"
            f" the {MIN_TAKEOFF_CHARGE_PCT}% takeoff floor"
        )
    return None


def add_sortie(
    conn: sqlite3.Connection,
    actor: str,
    *,
    show_code: str,
    unit_code: str,
    battery_code: str,
    zone_code: str,
    sequence: int,
    description: str,
    effect: str,
    altitude_m: int,
    speed_kmh: int,
    duration_minutes: int,
    audience_distance_m: int,
    notes: str = "",
) -> dict[str, Any]:
    """Add one sortie to a draft or risk-assessed show.

    Every gate is checked at planning time, not left for approval:
    the unit active, the zone in this show and not an exclusion
    zone, altitude at or under the lower of the aircraft and zone
    caps, speed at or under the aircraft maximum, audience distance
    at or beyond the zone minimum, the PIC (if named) licensed for
    the aircraft class, and the battery flyable with enough charge
    to land with reserve after this and every other planned sortie
    it powers in the show.
    """
    actor = require_actor(actor)
    choice(effect, SORTIE_EFFECTS, "effect")
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    bounded_int(altitude_m, "altitude_m", minimum=1, maximum=500)
    bounded_int(speed_kmh, "speed_kmh", minimum=1, maximum=200)
    bounded_int(duration_minutes, "duration_minutes", minimum=1, maximum=120)
    bounded_int(audience_distance_m, "audience_distance_m", minimum=0, maximum=10_000)
    show = _show_record(conn, show_code)
    _refuse_frozen_show(show, "sorties")
    unit = _unit_record(conn, unit_code)
    if unit["status"] != "active":
        raise StateError(
            f"drone unit {unit['code']} is {unit['status']}; sorties need an active unit",
            code="drone_unit_not_active",
        )
    zone = _zone_record(conn, zone_code)
    if int(zone["show_id"]) != int(show["id"]):
        raise ValidationError(
            f"zone {zone['code']} belongs to show {zone['show_code']}, not {show['code']}",
            code="zone_show_mismatch",
        )
    if zone["kind"] == "exclusion":
        raise StateError(
            f"zone {zone['code']} is an exclusion zone; no sortie flies there",
            code="exclusion_zone_sortie",
        )
    cap = min(int(unit["max_altitude_m"]), int(zone["max_altitude_m"]))
    if altitude_m > cap:
        raise ValidationError(
            f"altitude_m {altitude_m} exceeds the {cap} m cap"
            f" (unit {unit['max_altitude_m']} m, zone {zone['max_altitude_m']} m)",
            code="sortie_altitude_over_cap",
        )
    if speed_kmh > int(unit["max_speed_kmh"]):
        raise ValidationError(
            f"speed_kmh {speed_kmh} exceeds unit {unit['code']}"
            f" maximum {unit['max_speed_kmh']} km/h",
            code="sortie_speed_over_max",
        )
    if audience_distance_m < int(zone["min_audience_distance_m"]):
        raise ValidationError(
            f"audience_distance_m {audience_distance_m} is inside zone"
            f" {zone['code']} minimum {zone['min_audience_distance_m']} m",
            code="sortie_audience_distance",
        )
    if show["pic_person_id"] is not None:
        pilot = _pilot_for_person(conn, int(show["pic_person_id"]))
        if pilot is not None and not licence_covers(
            str(pilot["licence_class"]), str(unit["aircraft_class"])
        ):
            raise StateError(
                f"PIC {pilot['person_code']} holds a {pilot['licence_class']} licence,"
                f" which does not cover {unit['aircraft_class']} unit {unit['code']}",
                code="pic_licence_class",
            )
    battery = _battery_record(conn, battery_code)
    refusal = _battery_flight_refusal(battery)
    if refusal is not None:
        raise StateError(refusal, code="drone_battery_not_flyable")
    estimate = estimated_consumption_pct(
        str(unit["aircraft_class"]), duration_minutes, speed_kmh, int(unit["max_speed_kmh"])
    )
    planned = _planned_battery_drain(conn, int(show["id"]), int(battery["id"]))
    landing = int(battery["charge_pct"]) - planned - estimate
    if landing < BATTERY_RESERVE_PCT:
        raise StateError(
            f"battery {battery['code']} would land at {landing}%"
            f" (charge {battery['charge_pct']}%, already planned {planned}%,"
            f" this sortie {estimate}%); reserve is {BATTERY_RESERVE_PCT}%",
            code="battery_reserve",
        )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM drone_sorties WHERE show_id = ? AND sequence = ?",
            (show["id"], sequence),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"drone show {show['code']} already has sortie sequence {sequence}",
                code="drone_sortie_exists",
            )
        cursor = conn.execute(
            "INSERT INTO drone_sorties (show_id, unit_id, battery_id, zone_id,"
            " sequence, description, effect, altitude_m, speed_kmh,"
            " duration_minutes, audience_distance_m, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                show["id"],
                unit["id"],
                battery["id"],
                zone["id"],
                sequence,
                clean_text(description, "description"),
                effect,
                altitude_m,
                speed_kmh,
                duration_minutes,
                audience_distance_m,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.sortie_add",
            "drone_sortie",
            int(cursor.lastrowid or 0),
            {
                "show": show["code"],
                "unit": unit["code"],
                "battery": battery["code"],
                "zone": zone["code"],
                "sequence": sequence,
                "estimated_consumption_pct": estimate,
            },
        )
    return _sortie_record(conn, int(cursor.lastrowid or 0))


def list_sorties(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    unit_code: str | None = None,
    battery_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Sorties by show and sequence, optionally filtered."""
    if status is not None:
        choice(status, SORTIE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("t.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if unit_code is not None:
        clauses.append("t.unit_id = ?")
        params.append(_unit_record(conn, unit_code)["id"])
    if battery_code is not None:
        clauses.append("t.battery_id = ?")
        params.append(_battery_record(conn, battery_code)["id"])
    if status is not None:
        clauses.append("t.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT t.*, s.code AS show_code, u.code AS unit_code,"
        " u.aircraft_class AS unit_class, u.max_speed_kmh AS unit_max_speed_kmh,"
        " u.max_altitude_m AS unit_max_altitude_m, u.status AS unit_status,"
        " b.code AS battery_code, z.code AS zone_code, z.kind AS zone_kind,"
        " z.max_altitude_m AS zone_max_altitude_m,"
        " z.min_audience_distance_m AS zone_min_audience_distance_m"
        " FROM drone_sorties t"
        " JOIN drone_shows s ON s.id = t.show_id"
        " JOIN drone_units u ON u.id = t.unit_id"
        " JOIN drone_batteries b ON b.id = t.battery_id"
        f" JOIN drone_zones z ON z.id = t.zone_id {where}"
        " ORDER BY s.code, t.sequence",
        params,
    ).fetchall()
    return [_sortie_view(dict(row)) for row in rows]


def cancel_sortie(
    conn: sqlite3.Connection, actor: str, show_code: str, sequence: int
) -> dict[str, Any]:
    """Cancel one planned sortie of a draft or risk-assessed show.

    The sequence is kept, so the gap blocks approval until the
    remaining plan is contiguous from 1 again -- cancelling the
    last sortie is the clean way to shorten a show.
    """
    actor = require_actor(actor)
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    show = _show_record(conn, show_code)
    _refuse_frozen_show(show, "sortie cancellations")
    row = conn.execute(
        "SELECT id FROM drone_sorties WHERE show_id = ? AND sequence = ?",
        (show["id"], sequence),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"drone show {show['code']} has no sortie sequence {sequence}",
            code="drone_sortie_not_found",
        )
    sortie = _sortie_record(conn, int(row["id"]))
    if sortie["status"] != "planned":
        raise StateError(
            f"sortie {sequence} of {show['code']} is {sortie['status']}" " and cannot be cancelled",
            code="drone_sortie_not_planned",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_sorties SET status = 'cancelled' WHERE id = ?", (sortie["id"],))
        audit.record(
            conn,
            actor,
            "drones.sortie_cancel",
            "drone_sortie",
            int(sortie["id"]),
            {"show": show["code"], "sequence": sequence},
        )
    return _sortie_record(conn, int(sortie["id"]))


def _complete_sortie_in_txn(
    conn: sqlite3.Connection,
    actor: str,
    show: dict[str, Any],
    sortie: dict[str, Any],
    *,
    flown_on: date,
    actual_minutes: int,
    drain_pct: int,
) -> bool:
    """Log one flown sortie and its cascade; call inside mutate.

    Adds the minutes to the aircraft and the PIC, drains the
    battery and logs one cycle, retiring the pack if it crosses
    the health floor or cycle ceiling. Returns whether the pack
    was retired by this flight. The caller walks the show to
    ``flown`` when no planned sortie remains.
    """
    conn.execute(
        "UPDATE drone_sorties SET status = 'flown', flown_minutes = ?,"
        " battery_drain_pct = ?, flown_on = ? WHERE id = ?",
        (actual_minutes, drain_pct, flown_on.isoformat(), sortie["id"]),
    )
    conn.execute(
        "UPDATE drone_units SET flight_minutes = flight_minutes + ? WHERE id = ?",
        (actual_minutes, sortie["unit_id"]),
    )
    if show["pic_person_id"] is not None:
        conn.execute(
            "UPDATE drone_pilots SET flight_minutes = flight_minutes + ?" " WHERE person_id = ?",
            (actual_minutes, show["pic_person_id"]),
        )
    battery_row = conn.execute(
        "SELECT * FROM drone_batteries WHERE id = ?", (sortie["battery_id"],)
    ).fetchone()
    battery = dict(battery_row)
    new_charge = max(0, int(battery["charge_pct"]) - drain_pct)
    new_cycles = int(battery["cycles"]) + 1
    retired = (
        int(battery["health_pct"]) < MIN_BATTERY_HEALTH_PCT or new_cycles >= MAX_BATTERY_CYCLES
    )
    conn.execute(
        "UPDATE drone_batteries SET charge_pct = ?, cycles = ?, status = ? WHERE id = ?",
        (new_charge, new_cycles, "retired" if retired else battery["status"], battery["id"]),
    )
    audit.record(
        conn,
        actor,
        "drones.sortie_complete",
        "drone_sortie",
        int(sortie["id"]),
        {
            "show": show["code"],
            "sequence": sortie["sequence"],
            "unit": sortie["unit_code"],
            "battery": sortie["battery_code"],
            "flown_minutes": actual_minutes,
            "battery_drain_pct": drain_pct,
            "battery_charge_pct": new_charge,
            "battery_cycles": new_cycles,
            "battery_retired": retired,
            "flown_on": flown_on.isoformat(),
        },
    )
    return retired


def _walk_show_flown(
    conn: sqlite3.Connection, actor: str, show: dict[str, Any], flown_on: date
) -> bool:
    """Walk an approved show to flown when nothing planned remains."""
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM drone_sorties WHERE show_id = ? AND status = 'planned'",
        (show["id"],),
    ).fetchone()
    if int(row["n"]) or show["status"] != "approved":
        return False
    conn.execute(
        "UPDATE drone_shows SET status = 'flown', flown_on = ? WHERE id = ?",
        (flown_on.isoformat(), show["id"]),
    )
    audit.record(
        conn,
        actor,
        "drones.show_flown",
        "drone_show",
        int(show["id"]),
        {"code": show["code"], "flown_on": flown_on.isoformat()},
    )
    return True


def complete_sortie(
    conn: sqlite3.Connection,
    actor: str,
    show_code: str,
    sequence: int,
    *,
    flown_on: str,
    actual_minutes: int | None = None,
    battery_drain_pct: int | None = None,
) -> dict[str, Any]:
    """Log one sortie of an approved show as flown, with its cascade.

    Actual minutes default to the planned duration and the drain
    to the house estimate for those minutes; recorded telemetry
    may replace either. The battery must actually hold the drain:
    a pack cannot land below empty on paper. Completing the last
    planned sortie walks the show to ``flown``.
    """
    actor = require_actor(actor)
    day = parse_date(flown_on, "flown_on")
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    if actual_minutes is not None:
        bounded_int(actual_minutes, "actual_minutes", minimum=1, maximum=480)
    if battery_drain_pct is not None:
        bounded_int(battery_drain_pct, "battery_drain_pct", minimum=0, maximum=100)
    show = _show_record(conn, show_code)
    if show["status"] != "approved":
        raise StateError(
            f"drone show {show['code']} is {show['status']};"
            " only an approved show flies sorties",
            code="drone_show_not_approved",
        )
    row = conn.execute(
        "SELECT id FROM drone_sorties WHERE show_id = ? AND sequence = ?",
        (show["id"], sequence),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"drone show {show['code']} has no sortie sequence {sequence}",
            code="drone_sortie_not_found",
        )
    sortie = _sortie_record(conn, int(row["id"]))
    if sortie["status"] != "planned":
        raise StateError(
            f"sortie {sequence} of {show['code']} is {sortie['status']}",
            code="drone_sortie_not_planned",
        )
    minutes = int(sortie["duration_minutes"]) if actual_minutes is None else actual_minutes
    drain = (
        estimated_consumption_pct(
            str(sortie["unit_class"]),
            min(minutes, 120),
            int(sortie["speed_kmh"]),
            int(sortie["unit_max_speed_kmh"]),
        )
        if battery_drain_pct is None
        else battery_drain_pct
    )
    battery = _battery_record(conn, str(sortie["battery_code"]))
    if drain > int(battery["charge_pct"]):
        raise StateError(
            f"battery {battery['code']} holds {battery['charge_pct']}%;"
            f" a {drain}% drain cannot be logged against it",
            code="battery_drain_over_charge",
        )
    with mutate(conn):
        retired = _complete_sortie_in_txn(
            conn, actor, show, sortie, flown_on=day, actual_minutes=minutes, drain_pct=drain
        )
        walked = _walk_show_flown(conn, actor, show, day)
    made = _sortie_record(conn, int(sortie["id"]))
    made["show_status"] = _show_record(conn, str(show["code"]))["status"]
    made["show_flown"] = walked
    made["battery_retired"] = retired
    return made


def mark_show_flown(
    conn: sqlite3.Connection, actor: str, code: str, *, flown_on: str
) -> dict[str, Any]:
    """Mark an approved show flown, completing every planned sortie.

    Each remaining sortie completes at its planned duration and
    estimated drain, with the full cascade to aircraft, PIC and
    batteries. The whole show is refused up front if any battery
    cannot cover the cumulative drain of its remaining sorties:
    half a show is never logged.
    """
    actor = require_actor(actor)
    day = parse_date(flown_on, "flown_on")
    show = _show_record(conn, code)
    if show["status"] == "flown":
        raise StateError(f"drone show {show['code']} has already flown", code="no_change")
    if show["status"] != "approved":
        raise StateError(
            f"drone show {show['code']} is {show['status']};"
            " only an approved show can be marked flown",
            code="drone_show_not_approved",
        )
    planned = [
        t for t in list_sorties(conn, show_code=str(show["code"])) if t["status"] == "planned"
    ]
    owed: dict[str, int] = {}
    for sortie in planned:
        owed[str(sortie["battery_code"])] = owed.get(str(sortie["battery_code"]), 0) + int(
            sortie["estimated_consumption_pct"]
        )
    for battery_code, drain in owed.items():
        battery = _battery_record(conn, battery_code)
        if drain > int(battery["charge_pct"]):
            raise StateError(
                f"battery {battery_code} holds {battery['charge_pct']}%;"
                f" the remaining sorties need {drain}%",
                code="battery_drain_over_charge",
            )
    retired_batteries: list[str] = []
    with mutate(conn):
        for sortie in planned:
            if _complete_sortie_in_txn(
                conn,
                actor,
                show,
                sortie,
                flown_on=day,
                actual_minutes=int(sortie["duration_minutes"]),
                drain_pct=int(sortie["estimated_consumption_pct"]),
            ):
                retired_batteries.append(str(sortie["battery_code"]))
        _walk_show_flown(conn, actor, show, day)
    made = get_show(conn, code)
    made["completed_sorties"] = len(planned)
    made["retired_batteries"] = retired_batteries
    return made


# ------------------------------------------------------------------ weather


def add_weather(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_code: str,
    recorded_at: str,
    recorded_by: str,
    wind_kmh: int,
    gust_kmh: int,
    visibility_m: int,
    performance_id: int | None = None,
    temperature_c: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one weather reading against a show.

    A gust below the sustained wind is a transcription error, not
    weather. A reading tied to a performance must belong to the
    show's own production. The latest reading governs readiness;
    recording bad weather does not itself drop an approval, but
    the gate will refuse to call the show ready while it stands.
    """
    actor = require_actor(actor)
    weather_code = clean_code(code, "weather code")
    recorded = parse_datetime(recorded_at, "recorded_at")
    bounded_int(wind_kmh, "wind_kmh", minimum=0, maximum=300)
    bounded_int(gust_kmh, "gust_kmh", minimum=0, maximum=300)
    bounded_int(visibility_m, "visibility_m", minimum=0, maximum=100_000)
    if temperature_c is not None:
        bounded_int(temperature_c, "temperature_c", minimum=-60, maximum=60)
    if gust_kmh < wind_kmh:
        raise ValidationError(
            f"gust_kmh {gust_kmh} is below wind_kmh {wind_kmh}", code="weather_gust"
        )
    show = _show_record(conn, show_code)
    _refuse_retired_show(show, "weather records")
    if performance_id is not None:
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(show["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} belongs to"
                f" {performance['production_code']}, not {show['production_code']}",
                code="performance_show_mismatch",
            )
    with mutate(conn):
        _unique_code(conn, "drone_weather", weather_code, "drone weather")
        cursor = conn.execute(
            "INSERT INTO drone_weather (code, show_id, performance_id, recorded_at,"
            " recorded_by, wind_kmh, gust_kmh, visibility_m, temperature_c, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                weather_code,
                show["id"],
                performance_id,
                format_datetime(recorded),
                clean_text(recorded_by, "recorded_by"),
                wind_kmh,
                gust_kmh,
                visibility_m,
                temperature_c,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.weather_add",
            "drone_weather",
            int(cursor.lastrowid or 0),
            {
                "code": weather_code,
                "show": show["code"],
                "wind_kmh": wind_kmh,
                "gust_kmh": gust_kmh,
                "visibility_m": visibility_m,
                "performance_id": performance_id,
            },
        )
    made = _weather_record(conn, weather_code)
    classes = _show_aircraft_classes(conn, int(show["id"]))
    made["within_limits"] = all(
        weather_within_limits(cls, wind_kmh, gust_kmh, visibility_m) for cls in classes
    )
    made["judged_classes"] = classes
    return made


def list_weather(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Weather records by show, time and code, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("w.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if performance_id is not None:
        clauses.append("w.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT w.*, s.code AS show_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM drone_weather w"
        " JOIN drone_shows s ON s.id = w.show_id"
        " LEFT JOIN performances pf ON pf.id = w.performance_id"
        f" LEFT JOIN productions pr ON pr.id = pf.production_id {where}"
        " ORDER BY s.code, w.recorded_at, w.id",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def _latest_weather(
    conn: sqlite3.Connection, show_id: int, performance_id: int | None = None
) -> dict[str, Any] | None:
    """Latest weather for a show, or for one performance of it.

    A performance reading is the latest record naming that
    performance; show-level readiness takes the latest record of
    the show whatever it names, because the sky does not care
    which curtain it was measured for.
    """
    if performance_id is None:
        row = conn.execute(
            "SELECT * FROM drone_weather WHERE show_id = ?"
            " ORDER BY recorded_at DESC, id DESC LIMIT 1",
            (show_id,),
        ).fetchone()
    else:
        row = conn.execute(
            "SELECT * FROM drone_weather WHERE show_id = ? AND performance_id = ?"
            " ORDER BY recorded_at DESC, id DESC LIMIT 1",
            (show_id, performance_id),
        ).fetchone()
    return dict(row) if row is not None else None


def _weather_blockers(weather: dict[str, Any], classes: list[str]) -> list[dict[str, str]]:
    """Blockers for one reading judged against each class flown."""
    blockers: list[dict[str, str]] = []
    for cls in classes:
        limits = weather_limits(cls)
        if int(weather["wind_kmh"]) > limits["wind_limit_kmh"]:
            blockers.append(
                {
                    "code": "weather_wind",
                    "message": (
                        f"latest weather {weather['code']}: wind {weather['wind_kmh']}"
                        f" km/h over the {cls} limit {limits['wind_limit_kmh']} km/h"
                    ),
                }
            )
        if int(weather["gust_kmh"]) > limits["gust_limit_kmh"]:
            blockers.append(
                {
                    "code": "weather_gust",
                    "message": (
                        f"latest weather {weather['code']}: gust {weather['gust_kmh']}"
                        f" km/h over the {cls} limit {limits['gust_limit_kmh']} km/h"
                    ),
                }
            )
        if int(weather["visibility_m"]) < limits["visibility_min_m"]:
            blockers.append(
                {
                    "code": "weather_visibility",
                    "message": (
                        f"latest weather {weather['code']}: visibility"
                        f" {weather['visibility_m']} m under the {cls} minimum"
                        f" {limits['visibility_min_m']} m"
                    ),
                }
            )
    return blockers


# ------------------------------------------------------------------- checks


def add_check(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_code: str,
    kind: str,
    result: str,
    checked_at: str,
    checked_by: str,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one pre-flight check; a fail drops an approved show.

    A check tied to a performance must belong to the show's own
    production -- checks for another production's curtain prove
    nothing about this show.
    """
    actor = require_actor(actor)
    check_code = clean_code(code, "check code")
    choice(kind, CHECK_KINDS, "kind")
    choice(result, CHECK_RESULTS, "result")
    checked = parse_datetime(checked_at, "checked_at")
    show = _show_record(conn, show_code)
    _refuse_retired_show(show, "checks")
    if performance_id is not None:
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(show["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} belongs to"
                f" {performance['production_code']}, not {show['production_code']}",
                code="performance_show_mismatch",
            )
    with mutate(conn):
        _unique_code(conn, "drone_checks", check_code, "drone check")
        cursor = conn.execute(
            "INSERT INTO drone_checks (code, show_id, performance_id, kind,"
            " result, checked_at, checked_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check_code,
                show["id"],
                performance_id,
                kind,
                result,
                format_datetime(checked),
                clean_text(checked_by, "checked_by"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.check_add",
            "drone_check",
            int(cursor.lastrowid or 0),
            {
                "code": check_code,
                "show": show["code"],
                "kind": kind,
                "result": result,
                "performance_id": performance_id,
            },
        )
        dropped = False
        if result == "fail":
            dropped = _drop_approved_show(conn, actor, show, f"failing {kind} check {check_code}")
    made = _check_record(conn, check_code)
    made["show_status"] = _show_record(conn, str(show["code"]))["status"]
    made["dropped_approval"] = dropped
    return made


def list_checks(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    performance_id: int | None = None,
    kind: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """Checks by show, time and code, optionally filtered."""
    if kind is not None:
        choice(kind, CHECK_KINDS, "kind")
    if result is not None:
        choice(result, CHECK_RESULTS, "result")
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("k.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if performance_id is not None:
        clauses.append("k.performance_id = ?")
        params.append(performance_id)
    if kind is not None:
        clauses.append("k.kind = ?")
        params.append(kind)
    if result is not None:
        clauses.append("k.result = ?")
        params.append(result)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT k.*, s.code AS show_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM drone_checks k"
        " JOIN drone_shows s ON s.id = k.show_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        f" LEFT JOIN productions pr ON pr.id = pf.production_id {where}"
        " ORDER BY s.code, k.checked_at, k.id",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def _latest_checks(
    conn: sqlite3.Connection, show_id: int, performance_id: int
) -> dict[str, dict[str, Any]]:
    """Latest check of each kind for one show at one performance."""
    latest: dict[str, dict[str, Any]] = {}
    for check in list_checks(conn, performance_id=performance_id):
        if int(check["show_id"]) == show_id:
            latest[str(check["kind"])] = check
    return latest


# ---------------------------------------------------------------- incidents


def _insert_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_id: int | None,
    unit_id: int | None,
    reported_by: str,
    severity: str,
    description: str,
    notes: str = "",
) -> int:
    """Insert one incident and its audit row; call inside mutate."""
    cursor = conn.execute(
        "INSERT INTO drone_incidents (code, show_id, unit_id, reported_by,"
        " severity, description, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, show_id, unit_id, reported_by, severity, description, notes),
    )
    incident_id = int(cursor.lastrowid or 0)
    audit.record(
        conn,
        actor,
        "drones.incident_add",
        "drone_incident",
        incident_id,
        {"code": code, "severity": severity, "reported_by": reported_by},
    )
    return incident_id


def _drop_shows_for_critical(
    conn: sqlite3.Connection,
    actor: str,
    *,
    show: dict[str, Any] | None,
    unit_id: int | None,
    incident_code: str,
) -> list[str]:
    """Drop approved shows a critical incident touches; inside mutate."""
    dropped: list[str] = []
    candidates: list[dict[str, Any]] = []
    if show is not None:
        candidates.append(show)
    if unit_id is not None:
        rows = conn.execute(
            "SELECT DISTINCT s.code FROM drone_shows s"
            " JOIN drone_sorties t ON t.show_id = s.id"
            " WHERE t.unit_id = ? AND s.status = 'approved' ORDER BY s.code",
            (unit_id,),
        ).fetchall()
        for row in rows:
            record = _show_record(conn, str(row["code"]))
            if all(int(record["id"]) != int(other["id"]) for other in candidates):
                candidates.append(record)
    for candidate in candidates:
        if _drop_approved_show(conn, actor, candidate, f"critical incident {incident_code}"):
            dropped.append(str(candidate["code"]))
    return dropped


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    reported_by: str,
    severity: str,
    description: str,
    show_code: str | None = None,
    unit_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Report one incident against a show, a unit, or both.

    An incident attached to neither proves nothing and blocks
    nothing, so at least one attachment is required. A critical
    incident drops every approved show it touches -- its own show,
    and any approved show whose sorties use its unit.
    """
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, INCIDENT_SEVERITIES, "severity")
    if show_code is None and unit_code is None:
        raise ValidationError(
            "an incident needs a show, a unit, or both", code="incident_unattached"
        )
    show = _show_record(conn, show_code) if show_code is not None else None
    unit = _unit_record(conn, unit_code) if unit_code is not None else None
    with mutate(conn):
        _unique_code(conn, "drone_incidents", incident_code, "drone incident")
        _insert_incident(
            conn,
            actor,
            code=incident_code,
            show_id=int(show["id"]) if show is not None else None,
            unit_id=int(unit["id"]) if unit is not None else None,
            reported_by=clean_text(reported_by, "reported_by"),
            severity=severity,
            description=clean_text(description, "description", max_length=1000),
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
        dropped: list[str] = []
        if severity == "critical":
            dropped = _drop_shows_for_critical(
                conn,
                actor,
                show=show,
                unit_id=int(unit["id"]) if unit is not None else None,
                incident_code=incident_code,
            )
    made = _incident_record(conn, incident_code)
    made["dropped_shows"] = dropped
    return made


def list_incidents(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    unit_code: str | None = None,
    status: str | None = None,
    severity: str | None = None,
) -> list[dict[str, Any]]:
    """Incidents by code, optionally filtered."""
    if status is not None:
        choice(status, INCIDENT_STATUSES, "status")
    if severity is not None:
        choice(severity, INCIDENT_SEVERITIES, "severity")
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("i.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if unit_code is not None:
        clauses.append("i.unit_id = ?")
        params.append(_unit_record(conn, unit_code)["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("i.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.*, s.code AS show_code, u.code AS unit_code"
        " FROM drone_incidents i"
        " LEFT JOIN drone_shows s ON s.id = i.show_id"
        f" LEFT JOIN drone_units u ON u.id = i.unit_id {where}"
        " ORDER BY i.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def review_incident(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open incident under review."""
    actor = require_actor(actor)
    incident = _incident_record(conn, code)
    if incident["status"] == "under_review":
        raise StateError(
            f"drone incident {incident['code']} is already under review", code="no_change"
        )
    if incident["status"] == "resolved":
        raise StateError(
            f"drone incident {incident['code']} is resolved", code="drone_incident_resolved"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_incidents SET status = 'under_review' WHERE id = ?", (incident["id"],)
        )
        audit.record(
            conn,
            actor,
            "drones.incident_review",
            "drone_incident",
            int(incident["id"]),
            {"code": incident["code"]},
        )
    return _incident_record(conn, code)


def resolve_incident(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    resolution: str,
    resolved_by: str | None = None,
) -> dict[str, Any]:
    """Resolve an incident; the resolver is not the reporter."""
    actor = require_actor(actor)
    resolver = clean_text(resolved_by, "resolved_by") if resolved_by is not None else actor
    incident = _incident_record(conn, code)
    if incident["status"] == "resolved":
        raise StateError(f"drone incident {incident['code']} is already resolved", code="no_change")
    if resolver.casefold() == str(incident["reported_by"]).casefold():
        raise StateError(
            f"resolver {resolver} reported {incident['code']};" " resolution needs a second person",
            code="resolver_is_reporter",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), resolver, incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "drones.incident_resolve",
            "drone_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolved_by": resolver},
        )
    return _incident_record(conn, code)


def _open_incidents_for_show(
    conn: sqlite3.Connection, show: dict[str, Any]
) -> list[dict[str, Any]]:
    """Open incidents on the show or on units its sorties use."""
    rows = conn.execute(
        "SELECT DISTINCT i.code, i.severity, i.status FROM drone_incidents i"
        " LEFT JOIN drone_sorties t ON t.unit_id = i.unit_id AND t.show_id = ?"
        " WHERE i.status IN ('open', 'under_review')"
        " AND (i.show_id = ? OR t.id IS NOT NULL) ORDER BY i.code",
        (show["id"], show["id"]),
    ).fetchall()
    return [dict(row) for row in rows]


# -------------------------------------------------------------- maintenance


def add_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    unit_code: str,
    kind: str,
    scheduled_on: str,
    cost_cents: int = 0,
    technician: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule maintenance on a unit; the cost is an estimate."""
    actor = require_actor(actor)
    maintenance_code = clean_code(code, "maintenance code")
    choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    unit = _unit_record(conn, unit_code)
    if unit["status"] == "retired":
        raise StateError(
            f"drone unit {unit['code']} is retired; no new maintenance",
            code="drone_unit_retired",
        )
    with mutate(conn):
        _unique_code(conn, "drone_maintenance", maintenance_code, "drone maintenance")
        cursor = conn.execute(
            "INSERT INTO drone_maintenance (code, unit_id, kind, scheduled_on,"
            " cost_cents, technician, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                maintenance_code,
                unit["id"],
                kind,
                scheduled.isoformat(),
                cost_cents,
                clean_text(technician, "technician", allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.maintenance_add",
            "drone_maintenance",
            int(cursor.lastrowid or 0),
            {"code": maintenance_code, "unit": unit["code"], "kind": kind},
        )
    return _maintenance_record(conn, maintenance_code)


def list_maintenance(
    conn: sqlite3.Connection,
    *,
    unit_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Maintenance by unit, schedule and code, optionally filtered."""
    if status is not None:
        choice(status, MAINTENANCE_STATUSES, "status")
    if kind is not None:
        choice(kind, MAINTENANCE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if unit_code is not None:
        clauses.append("m.unit_id = ?")
        params.append(_unit_record(conn, unit_code)["id"])
    if status is not None:
        clauses.append("m.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.*, u.code AS unit_code, u.status AS unit_status"
        " FROM drone_maintenance m JOIN drone_units u ON u.id = m.unit_id"
        f" {where} ORDER BY u.code, m.scheduled_on, m.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def _release_unit_if_idle(conn: sqlite3.Connection, unit_id: int) -> bool:
    """Return a maintenance unit to active when no job is running.

    Call inside mutate, after the finishing job has left
    ``in_progress``. A retired unit is never revived.
    """
    unit = conn.execute("SELECT status FROM drone_units WHERE id = ?", (unit_id,)).fetchone()
    if unit is None or unit["status"] != "maintenance":
        return False
    running = conn.execute(
        "SELECT id FROM drone_maintenance WHERE unit_id = ? AND status = 'in_progress'",
        (unit_id,),
    ).fetchone()
    if running is not None:
        return False
    conn.execute("UPDATE drone_units SET status = 'active' WHERE id = ?", (unit_id,))
    return True


def start_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Start scheduled maintenance.

    Starting a repair or motor service takes an active unit into
    ``maintenance``: it leaves the sortie pool and the hire pool
    until the work finishes. Inspection, calibration and firmware
    are bench work that does not change the unit's status.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"drone maintenance {job['code']} is {job['status']};" " only scheduled work can start",
            code="drone_maintenance_not_scheduled",
        )
    if job["unit_status"] == "retired":
        raise StateError(f"drone unit {job['unit_code']} is retired", code="drone_unit_retired")
    with mutate(conn):
        conn.execute(
            "UPDATE drone_maintenance SET status = 'in_progress' WHERE id = ?", (job["id"],)
        )
        unit_down = False
        if job["kind"] in UNIT_DOWN_KINDS and job["unit_status"] == "active":
            conn.execute(
                "UPDATE drone_units SET status = 'maintenance' WHERE id = ?", (job["unit_id"],)
            )
            unit_down = True
        audit.record(
            conn,
            actor,
            "drones.maintenance_start",
            "drone_maintenance",
            int(job["id"]),
            {"code": job["code"], "unit": job["unit_code"], "unit_down": unit_down},
        )
    return _maintenance_record(conn, code)


def complete_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    completed_on: str,
    cost_cents: int | None = None,
) -> dict[str, Any]:
    """Complete in-progress maintenance at its actual cost.

    Completion cannot predate the schedule. When the last
    in-progress job on a maintenance unit finishes, the unit
    returns to ``active``; a completed inspection or calibration
    restarts its 90-day clock.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"drone maintenance {job['code']} is {job['status']};"
            " only in-progress work can complete",
            code="drone_maintenance_not_in_progress",
        )
    if completed < parse_date(str(job["scheduled_on"])):
        raise ValidationError(
            f"completed_on {completed.isoformat()} is before scheduled_on"
            f" {job['scheduled_on']}",
            code="maintenance_completed_early",
        )
    final_cost = int(job["cost_cents"]) if cost_cents is None else cost_cents
    with mutate(conn):
        conn.execute(
            "UPDATE drone_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), final_cost, job["id"]),
        )
        released = _release_unit_if_idle(conn, int(job["unit_id"]))
        audit.record(
            conn,
            actor,
            "drones.maintenance_complete",
            "drone_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "unit": job["unit_code"],
                "completed_on": completed.isoformat(),
                "cost_cents": final_cost,
                "unit_released": released,
            },
        )
    return _maintenance_record(conn, code)


def cancel_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel scheduled or in-progress maintenance.

    Cancelling the last in-progress job on a maintenance unit
    returns it to ``active``, exactly as completing would: the
    unit is down because work is running, not as a punishment.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] not in ("scheduled", "in_progress"):
        raise StateError(
            f"drone maintenance {job['code']} is {job['status']} and cannot be cancelled",
            code="drone_maintenance_not_cancellable",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_maintenance SET status = 'cancelled' WHERE id = ?", (job["id"],))
        released = _release_unit_if_idle(conn, int(job["unit_id"]))
        audit.record(
            conn,
            actor,
            "drones.maintenance_cancel",
            "drone_maintenance",
            int(job["id"]),
            {"code": job["code"], "unit": job["unit_code"], "unit_released": released},
        )
    return _maintenance_record(conn, code)


# -------------------------------------------------------------------- hires


def add_hire(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    unit_code: str,
    hirer: str,
    starts_on: str,
    ends_on: str,
    fee_cents: int = 0,
    deposit_cents: int = 0,
    condition_out: str = "good",
    notes: str = "",
) -> dict[str, Any]:
    """Book one unit out to a hirer for an inclusive date window.

    The unit must be active, and no live (booked or out) hire of
    the same unit may overlap the window -- sharing a boundary day
    is an overlap, because the aircraft cannot be in two places.
    """
    actor = require_actor(actor)
    hire_code = clean_code(code, "hire code")
    choice(condition_out, HIRE_CONDITIONS, "condition_out")
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on must not be before starts_on", code="hire_window")
    bounded_cents(fee_cents, "fee_cents", maximum=MAX_VALUE_CENTS)
    bounded_cents(deposit_cents, "deposit_cents", maximum=MAX_VALUE_CENTS)
    unit = _unit_record(conn, unit_code)
    if unit["status"] != "active":
        raise StateError(
            f"drone unit {unit['code']} is {unit['status']}; hires need an active unit",
            code="drone_unit_not_active",
        )
    with mutate(conn):
        _unique_code(conn, "drone_hires", hire_code, "drone hire")
        clash = conn.execute(
            "SELECT code, starts_on, ends_on FROM drone_hires"
            " WHERE unit_id = ? AND status IN ('booked', 'out')"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on, code",
            (unit["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"drone unit {unit['code']} is already hired {clash['starts_on']}"
                f" to {clash['ends_on']} ({clash['code']})",
                code="drone_hire_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO drone_hires (code, unit_id, hirer, starts_on, ends_on,"
            " fee_cents, deposit_cents, condition_out, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hire_code,
                unit["id"],
                clean_text(hirer, "hirer"),
                starts.isoformat(),
                ends.isoformat(),
                fee_cents,
                deposit_cents,
                condition_out,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "drones.hire_add",
            "drone_hire",
            int(cursor.lastrowid or 0),
            {"code": hire_code, "unit": unit["code"], "fee_cents": fee_cents},
        )
    return _hire_record(conn, hire_code)


def list_hires(
    conn: sqlite3.Connection,
    *,
    unit_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Hires by unit, start date and code, optionally filtered."""
    if status is not None:
        choice(status, HIRE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if unit_code is not None:
        clauses.append("h.unit_id = ?")
        params.append(_unit_record(conn, unit_code)["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT h.*, u.code AS unit_code, u.status AS unit_status"
        " FROM drone_hires h JOIN drone_units u ON u.id = h.unit_id"
        f" {where} ORDER BY u.code, h.starts_on, h.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def hire_out(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a booked unit out; it must still be active to leave."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"drone hire {hire['code']} is {hire['status']}; only a booked hire can go out",
            code="drone_hire_not_booked",
        )
    if hire["unit_status"] != "active":
        raise StateError(
            f"drone unit {hire['unit_code']} is {hire['unit_status']}; it cannot go out",
            code="drone_unit_not_active",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_hires SET status = 'out' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "drones.hire_out",
            "drone_hire",
            int(hire["id"]),
            {"code": hire["code"], "unit": hire["unit_code"]},
        )
    return _hire_record(conn, code)


def _auto_code(conn: sqlite3.Connection, table: str, prefix: str, hire_code: str) -> str:
    base = f"{prefix}-{hire_code}"[:32].rstrip("-_")
    candidate = base
    suffix = 2
    while conn.execute(f"SELECT id FROM {table} WHERE code = ?", (candidate,)).fetchone():
        tail = f"-{suffix}"
        candidate = base[: 32 - len(tail)] + tail
        suffix += 1
    return candidate


def hire_return(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    condition_in: str,
    returned_on: str,
) -> dict[str, Any]:
    """Take a unit back from hire, recording its condition and date.

    The return cannot predate the hire window. A damaged return
    auto-files a medium incident in the actor's name, sends the
    unit to maintenance and opens a repair job already in
    progress, scheduled on the return date: the aircraft does not
    go back into the sortie or hire pool until that job completes
    or is cancelled.
    """
    actor = require_actor(actor)
    choice(condition_in, HIRE_CONDITIONS, "condition_in")
    returned = parse_date(returned_on, "returned_on")
    hire = _hire_record(conn, code)
    if hire["status"] != "out":
        raise StateError(
            f"drone hire {hire['code']} is {hire['status']}; only an out hire can return",
            code="drone_hire_not_out",
        )
    if returned < parse_date(str(hire["starts_on"])):
        raise ValidationError(
            f"returned_on {returned.isoformat()} is before starts_on {hire['starts_on']}",
            code="hire_return_early",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE drone_hires SET status = 'returned', condition_in = ?,"
            " returned_on = ? WHERE id = ?",
            (condition_in, returned.isoformat(), hire["id"]),
        )
        incident_code: str | None = None
        maintenance_code: str | None = None
        if condition_in == "damaged":
            incident_code = _auto_code(conn, "drone_incidents", "INC", str(hire["code"]))
            _insert_incident(
                conn,
                actor,
                code=incident_code,
                show_id=None,
                unit_id=int(hire["unit_id"]),
                reported_by=actor,
                severity="medium",
                description=(
                    f"Unit {hire['unit_code']} returned damaged from hire"
                    f" {hire['code']} ({hire['hirer']})"
                ),
            )
            maintenance_code = _auto_code(conn, "drone_maintenance", "MNT", str(hire["code"]))
            cursor = conn.execute(
                "INSERT INTO drone_maintenance (code, unit_id, kind, status,"
                " scheduled_on, notes) VALUES (?, ?, 'repair', 'in_progress', ?, ?)",
                (
                    maintenance_code,
                    hire["unit_id"],
                    returned.isoformat(),
                    f"Auto-opened by damaged hire return {hire['code']}",
                ),
            )
            audit.record(
                conn,
                actor,
                "drones.maintenance_add",
                "drone_maintenance",
                int(cursor.lastrowid or 0),
                {
                    "code": maintenance_code,
                    "unit": hire["unit_code"],
                    "kind": "repair",
                    "auto_from_hire": hire["code"],
                },
            )
            if hire["unit_status"] == "active":
                conn.execute(
                    "UPDATE drone_units SET status = 'maintenance' WHERE id = ?",
                    (hire["unit_id"],),
                )
        audit.record(
            conn,
            actor,
            "drones.hire_return",
            "drone_hire",
            int(hire["id"]),
            {
                "code": hire["code"],
                "unit": hire["unit_code"],
                "condition_in": condition_in,
                "returned_on": returned.isoformat(),
                "incident": incident_code,
                "maintenance": maintenance_code,
            },
        )
    made = _hire_record(conn, code)
    made["incident_code"] = incident_code
    made["maintenance_code"] = maintenance_code
    return made


def hire_cancel(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a booked hire; a unit already out must come back."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"drone hire {hire['code']} is {hire['status']}; only a booked hire can cancel",
            code="drone_hire_not_booked",
        )
    with mutate(conn):
        conn.execute("UPDATE drone_hires SET status = 'cancelled' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "drones.hire_cancel",
            "drone_hire",
            int(hire["id"]),
            {"code": hire["code"], "unit": hire["unit_code"]},
        )
    return _hire_record(conn, code)


# ------------------------------------------------------------------ reports


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one show on ``as_of``: blockers and warnings.

    Blockers: the show retired, flown or still in draft, no
    current PIC licensed for every aircraft class flown, no
    sorties or zones, sortie sequences not contiguous from 1, a
    planned sortie whose unit is not active or is out on hire that
    day, a sortie over its altitude cap or speed maximum or inside
    its zone's audience minimum, a battery that is not flyable or
    would land under the reserve after its cumulative planned
    drain, the latest weather outside the minima for a class
    flown, open incidents on the show or its units, and overdue
    inspection on a unit in use. Warnings never block: PIC licence
    or inspection running out inside 30 days, a battery near its
    health, cycle or charge floors, a sortie near its altitude
    cap, weather near its limits, and no weather recorded yet.
    Approval enforces exactly this gate.
    """
    day = parse_date(as_of, "as_of")
    show = _show_record(conn, code)
    sorties = list_sorties(conn, show_code=str(show["code"]))
    live = [t for t in sorties if t["status"] != "cancelled"]
    planned = [t for t in sorties if t["status"] == "planned"]
    zones = list_zones(conn, show_code=str(show["code"]))
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if show["status"] == "retired":
        blockers.append({"code": "show_retired", "message": "show is retired"})
    elif show["status"] == "flown":
        blockers.append({"code": "show_flown", "message": "show has already flown"})
    elif show["status"] == "draft":
        blockers.append({"code": "show_not_assessed", "message": "show has not been risk assessed"})
    blockers.extend(_pic_blockers(conn, show, day))
    if show["pic_person_id"] is not None:
        pilot = _pilot_for_person(conn, int(show["pic_person_id"]))
        if pilot is not None and _licence_state(pilot, day) == "current":
            expires = parse_date(str(pilot["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": "pic_licence_expiring",
                        "message": (
                            f"PIC licence expires {pilot['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
    if not live:
        blockers.append({"code": "no_sorties", "message": "no sorties"})
    if not zones:
        blockers.append({"code": "no_zones", "message": "no zones"})
    sequences = [int(t["sequence"]) for t in live]
    if sequences and sequences != list(range(1, len(sequences) + 1)):
        blockers.append(
            {
                "code": "sortie_sequence_gap",
                "message": f"sortie sequences {sequences} are not contiguous from 1",
            }
        )
    sortie_reports: list[dict[str, Any]] = []
    batteries_seen: dict[int, dict[str, Any]] = {}
    units_seen: dict[int, dict[str, Any]] = {}
    for sortie in planned:
        units_seen[int(sortie["unit_id"])] = sortie
        batteries_seen[int(sortie["battery_id"])] = sortie
        label = f"sortie {sortie['sequence']} ({sortie['unit_code']})"
        if sortie["unit_status"] != "active":
            blockers.append(
                {
                    "code": "sortie_unit_not_active",
                    "message": f"{label}: unit is {sortie['unit_status']}",
                }
            )
        if int(sortie["altitude_m"]) > int(sortie["altitude_cap_m"]):
            blockers.append(
                {
                    "code": "sortie_altitude_over_cap",
                    "message": (
                        f"{label}: {sortie['altitude_m']} m over the"
                        f" {sortie['altitude_cap_m']} m cap"
                    ),
                }
            )
        elif int(sortie["altitude_m"]) * 10 > int(sortie["altitude_cap_m"]) * 9:
            warnings.append(
                {
                    "code": "sortie_near_altitude_cap",
                    "message": (
                        f"{label}: {sortie['altitude_m']} m is over 90% of the"
                        f" {sortie['altitude_cap_m']} m cap"
                    ),
                }
            )
        if int(sortie["speed_kmh"]) > int(sortie["unit_max_speed_kmh"]):
            blockers.append(
                {
                    "code": "sortie_speed_over_max",
                    "message": (
                        f"{label}: {sortie['speed_kmh']} km/h over unit maximum"
                        f" {sortie['unit_max_speed_kmh']} km/h"
                    ),
                }
            )
        if int(sortie["audience_distance_m"]) < int(sortie["zone_min_audience_distance_m"]):
            blockers.append(
                {
                    "code": "sortie_audience_distance",
                    "message": (
                        f"{label}: {sortie['audience_distance_m']} m from the audience"
                        f" is inside zone {sortie['zone_code']} minimum"
                        f" {sortie['zone_min_audience_distance_m']} m"
                    ),
                }
            )
        sortie_reports.append(
            {
                "sequence": sortie["sequence"],
                "unit_code": sortie["unit_code"],
                "unit_class": sortie["unit_class"],
                "battery_code": sortie["battery_code"],
                "zone_code": sortie["zone_code"],
                "effect": sortie["effect"],
                "altitude_m": sortie["altitude_m"],
                "altitude_cap_m": sortie["altitude_cap_m"],
                "speed_kmh": sortie["speed_kmh"],
                "duration_minutes": sortie["duration_minutes"],
                "audience_distance_m": sortie["audience_distance_m"],
                "estimated_consumption_pct": sortie["estimated_consumption_pct"],
                "status": sortie["status"],
            }
        )
    battery_reports: list[dict[str, Any]] = []
    for battery_id, sortie in sorted(
        batteries_seen.items(), key=lambda item: str(item[1]["battery_code"])
    ):
        battery = _battery_record(conn, str(sortie["battery_code"]))
        planned_drain = _planned_battery_drain(conn, int(show["id"]), battery_id)
        landing = int(battery["charge_pct"]) - planned_drain
        refusal = _battery_flight_refusal(battery)
        if refusal is not None:
            blockers.append({"code": "battery_not_flyable", "message": refusal})
        elif landing < BATTERY_RESERVE_PCT:
            blockers.append(
                {
                    "code": "battery_reserve",
                    "message": (
                        f"battery {battery['code']} would land at {landing}%"
                        f" (charge {battery['charge_pct']}%, planned drain"
                        f" {planned_drain}%); reserve is {BATTERY_RESERVE_PCT}%"
                    ),
                }
            )
        if (
            int(battery["health_pct"]) < MIN_BATTERY_HEALTH_PCT + 10
            or int(battery["cycles"]) > MAX_BATTERY_CYCLES - 100
            or int(battery["charge_pct"]) < MIN_TAKEOFF_CHARGE_PCT + 20
        ) and refusal is None:
            warnings.append(
                {
                    "code": "battery_near_floor",
                    "message": (
                        f"battery {battery['code']}: health {battery['health_pct']}%,"
                        f" cycles {battery['cycles']}, charge {battery['charge_pct']}%"
                    ),
                }
            )
        battery_reports.append(
            {
                "battery_code": battery["code"],
                "status": battery["status"],
                "health_pct": battery["health_pct"],
                "cycles": battery["cycles"],
                "charge_pct": battery["charge_pct"],
                "planned_drain_pct": planned_drain,
                "landing_charge_pct": landing,
            }
        )
    classes = _show_aircraft_classes(conn, int(show["id"]))
    weather = _latest_weather(conn, int(show["id"]))
    weather_report: dict[str, Any] | None = None
    if weather is None:
        if planned:
            warnings.append(
                {"code": "weather_not_recorded", "message": "no weather recorded for this show"}
            )
    else:
        blockers.extend(_weather_blockers(weather, classes))
        for cls in classes:
            limits = weather_limits(cls)
            if (
                limits["wind_limit_kmh"] - 5 <= int(weather["wind_kmh"]) <= limits["wind_limit_kmh"]
                or limits["gust_limit_kmh"] - 5
                <= int(weather["gust_kmh"])
                <= limits["gust_limit_kmh"]
            ):
                warnings.append(
                    {
                        "code": "weather_near_limit",
                        "message": (
                            f"latest weather {weather['code']} is within 5 km/h of"
                            f" the {cls} wind or gust limit"
                        ),
                    }
                )
        weather_report = {
            "code": weather["code"],
            "recorded_at": weather["recorded_at"],
            "wind_kmh": weather["wind_kmh"],
            "gust_kmh": weather["gust_kmh"],
            "visibility_m": weather["visibility_m"],
            "within_limits": all(
                weather_within_limits(
                    cls,
                    int(weather["wind_kmh"]),
                    int(weather["gust_kmh"]),
                    int(weather["visibility_m"]),
                )
                for cls in classes
            ),
        }
    incidents = _open_incidents_for_show(conn, show)
    if incidents:
        named = ", ".join(
            f"{row['code']} ({row['severity']}, {row['status']})" for row in incidents
        )
        blockers.append({"code": "open_incidents", "message": f"open incident(s): {named}"})
    unit_reports: list[dict[str, Any]] = []
    for unit_id, sortie in sorted(units_seen.items(), key=lambda item: str(item[1]["unit_code"])):
        unit = _unit_record(conn, str(sortie["unit_code"]))
        due = inspection_due_on(conn, unit_id)
        if due is None:
            blockers.append(
                {
                    "code": "inspection_never_done",
                    "message": f"unit {unit['code']}: inspection never done",
                }
            )
        elif day > due:
            blockers.append(
                {
                    "code": "inspection_overdue",
                    "message": (
                        f"unit {unit['code']}: inspection ran out {due.isoformat()}"
                        f" ({(day - due).days} day(s) before {day.isoformat()})"
                    ),
                }
            )
        elif (due - day).days <= WARNING_WINDOW_DAYS:
            warnings.append(
                {
                    "code": "inspection_due_soon",
                    "message": (
                        f"unit {unit['code']}: inspection due {due.isoformat()}"
                        f" ({(due - day).days} day(s) after {day.isoformat()})"
                    ),
                }
            )
        hire = conn.execute(
            "SELECT code FROM drone_hires WHERE unit_id = ? AND status = 'out'"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY code",
            (unit_id, day.isoformat(), day.isoformat()),
        ).fetchone()
        if hire is not None:
            blockers.append(
                {
                    "code": "sortie_unit_on_hire",
                    "message": f"unit {unit['code']} is out on hire {hire['code']}",
                }
            )
        unit_reports.append(
            {
                "unit_code": unit["code"],
                "unit_class": unit["aircraft_class"],
                "unit_status": unit["status"],
                "flight_minutes": unit["flight_minutes"],
                "inspection_due_on": due.isoformat() if due is not None else None,
            }
        )
    return {
        "show_code": show["code"],
        "title": show["title"],
        "production_code": show["production_code"],
        "status": show["status"],
        "as_of": day.isoformat(),
        "pic_code": show["pic_code"],
        "aircraft_classes": classes,
        "sorties": sortie_reports,
        "units": unit_reports,
        "batteries": battery_reports,
        "weather": weather_report,
        "blockers": blockers,
        "warnings": warnings,
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "ready": not blockers,
    }


def performance_readiness(
    conn: sqlite3.Connection, code: str, performance_id: int
) -> dict[str, Any]:
    """Whether one show may fly at one performance.

    The show must be approved and still pass the readiness gate on
    the performance date, the latest check of every one of the six
    kinds for that performance must be a pass, and the latest
    weather recorded for that performance must exist, be no more
    than six hours old at curtain, not be recorded after curtain,
    and sit inside the minima for every class flown. A missing
    check or weather record blocks exactly like a failing one:
    unchecked is not checked, and unmeasured sky is not calm sky.
    """
    show = _show_record(conn, code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(show["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {show['production_code']}",
            code="performance_show_mismatch",
        )
    starts = parse_datetime(str(performance["starts_at"]))
    blockers: list[dict[str, str]] = []
    if show["status"] != "approved":
        blockers.append(
            {"code": "show_not_approved", "message": f"show is {show['status']}, not approved"}
        )
    gate = readiness(conn, str(show["code"]), as_of=starts.date().isoformat())
    blockers.extend(gate["blockers"])
    latest = _latest_checks(conn, int(show["id"]), performance_id)
    check_reports: list[dict[str, Any]] = []
    for kind in CHECK_KINDS:
        check = latest.get(kind)
        if check is None:
            blockers.append(
                {"code": "check_missing", "message": f"no {kind} check for this performance"}
            )
            check_reports.append({"kind": kind, "result": None, "code": None, "checked_at": None})
        else:
            if check["result"] != "pass":
                blockers.append(
                    {
                        "code": "check_failing",
                        "message": f"latest {kind} check {check['code']} failed",
                    }
                )
            check_reports.append(
                {
                    "kind": kind,
                    "result": check["result"],
                    "code": check["code"],
                    "checked_at": check["checked_at"],
                    "checked_by": check["checked_by"],
                }
            )
    weather = _latest_weather(conn, int(show["id"]), performance_id)
    weather_report: dict[str, Any] | None = None
    if weather is None:
        blockers.append(
            {"code": "weather_missing", "message": "no weather recorded for this performance"}
        )
    else:
        recorded = parse_datetime(str(weather["recorded_at"]))
        age = starts - recorded
        if age.total_seconds() < 0:
            blockers.append(
                {
                    "code": "weather_after_curtain",
                    "message": (
                        f"latest weather {weather['code']} was recorded"
                        f" {weather['recorded_at']}, after curtain"
                        f" {performance['starts_at']}"
                    ),
                }
            )
        elif age > timedelta(hours=WEATHER_MAX_AGE_HOURS):
            blockers.append(
                {
                    "code": "weather_stale",
                    "message": (
                        f"latest weather {weather['code']} was recorded"
                        f" {weather['recorded_at']}, more than"
                        f" {WEATHER_MAX_AGE_HOURS} hours before curtain"
                        f" {performance['starts_at']}"
                    ),
                }
            )
        classes = _show_aircraft_classes(conn, int(show["id"]))
        blockers.extend(_weather_blockers(weather, classes))
        weather_report = {
            "code": weather["code"],
            "recorded_at": weather["recorded_at"],
            "wind_kmh": weather["wind_kmh"],
            "gust_kmh": weather["gust_kmh"],
            "visibility_m": weather["visibility_m"],
            "within_limits": all(
                weather_within_limits(
                    cls,
                    int(weather["wind_kmh"]),
                    int(weather["gust_kmh"]),
                    int(weather["visibility_m"]),
                )
                for cls in classes
            ),
        }
    if performance["status"] in ("cancelled", "performed"):
        blockers.append(
            {
                "code": "performance_not_live",
                "message": f"performance is {performance['status']}",
            }
        )
    return {
        "show_code": show["code"],
        "production_code": show["production_code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "performance_status": performance["status"],
        "show_status": show["status"],
        "checks": check_reports,
        "weather": weather_report,
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = WARNING_WINDOW_DAYS,
) -> dict[str, Any]:
    """Inspection/calibration state across the live fleet.

    Retired units are excluded. A unit never inspected is overdue
    with ``days_overdue`` null (there is no due date to count
    from); otherwise overdue counts whole days past the due date,
    and due-soon covers the next ``within_days`` inclusive.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM drone_units WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        unit = _unit_record(conn, str(row["code"]))
        last = _last_inspection_on(conn, int(unit["id"]))
        due = inspection_due_on(conn, int(unit["id"]))
        entry: dict[str, Any] = {
            "unit_code": unit["code"],
            "status": unit["status"],
            "aircraft_class": unit["aircraft_class"],
            "last_inspection_on": last.isoformat() if last is not None else None,
            "due_on": due.isoformat() if due is not None else None,
            "days_overdue": None,
            "days_until_due": None,
        }
        if due is None:
            overdue.append(entry)
        elif day > due:
            entry["days_overdue"] = (day - due).days
            overdue.append(entry)
        elif (due - day).days <= within_days:
            entry["days_until_due"] = (due - day).days
            due_soon.append(entry)
    overdue.sort(key=lambda item: (item["due_on"] is not None, item["due_on"] or ""))
    due_soon.sort(key=lambda item: str(item["due_on"]))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
    }


def battery_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Battery fleet state: counts, health, charge and retirement.

    Average health and charge cover live (non-retired) packs and
    are reported in tenths of a percent so the arithmetic stays
    integer-exact. Retirement-due packs are live packs already
    past the health floor or cycle ceiling.
    """
    counts = {status: 0 for status in BATTERY_STATUSES}
    live = 0
    health_total = 0
    charge_total = 0
    cycles_total = 0
    value = 0
    retirement_due: list[dict[str, Any]] = []
    low_charge: list[dict[str, Any]] = []
    for battery in list_batteries(conn):
        counts[str(battery["status"])] += 1
        if battery["status"] == "retired":
            continue
        live += 1
        health_total += int(battery["health_pct"])
        charge_total += int(battery["charge_pct"])
        cycles_total += int(battery["cycles"])
        value += int(battery["purchase_cost_cents"])
        if battery["retirement_due"]:
            retirement_due.append(battery)
        if int(battery["charge_pct"]) < MIN_TAKEOFF_CHARGE_PCT:
            low_charge.append(battery)
    return {
        "counts": counts,
        "live_count": live,
        "live_value_cents": value,
        "average_health_pct_x10": (health_total * 10 // live) if live else 0,
        "average_charge_pct_x10": (charge_total * 10 // live) if live else 0,
        "total_cycles": cycles_total,
        "retirement_due": retirement_due,
        "retirement_due_count": len(retirement_due),
        "low_charge": low_charge,
        "low_charge_count": len(low_charge),
        "usable_count": len([b for b in list_batteries(conn) if b["usable"]]),
    }


def flight_report(conn: sqlite3.Connection) -> dict[str, Any]:
    """Flight-time totals per unit, per pilot and per show.

    Unit and pilot totals are the accumulated minutes logged by
    sortie completion; show totals split planned from flown.
    Hours are tenths of an hour, rounded half up.
    """
    units = [
        {
            "unit_code": unit["code"],
            "aircraft_class": unit["aircraft_class"],
            "status": unit["status"],
            "flight_minutes": unit["flight_minutes"],
            "flight_hours_x10": unit["flight_hours_x10"],
            "flown_sortie_count": unit["flown_sortie_count"],
        }
        for unit in list_units(conn)
    ]
    pilots = [
        {
            "pilot_code": pilot["code"],
            "person_code": pilot["person_code"],
            "licence_class": pilot["licence_class"],
            "status": pilot["status"],
            "flight_minutes": pilot["flight_minutes"],
            "flight_hours_x10": pilot["flight_hours_x10"],
        }
        for pilot in list_pilots(conn)
    ]
    shows = [
        {
            "show_code": show["code"],
            "production_code": show["production_code"],
            "status": show["status"],
            "planned_minutes": show["planned_minutes"],
            "flown_minutes": show["flown_minutes"],
            "flown_hours_x10": flight_hours_x10(int(show["flown_minutes"])),
        }
        for show in list_shows(conn)
    ]
    total_minutes = sum(int(unit["flight_minutes"]) for unit in units)
    return {
        "units": units,
        "pilots": pilots,
        "shows": shows,
        "total_flight_minutes": total_minutes,
        "total_flight_hours_x10": flight_hours_x10(total_minutes),
        "total_pilot_minutes": sum(int(pilot["flight_minutes"]) for pilot in pilots),
        "total_flown_show_minutes": sum(int(show["flown_minutes"]) for show in shows),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, shows, incidents, diary risks.

    Fleet value counts the live (non-retired) aircraft at purchase
    cost. Maintenance spend is completed work only. Expiring
    licences are current records running out inside 30 days;
    already-expired ones are counted separately. Shows not ready
    are live shows whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    overdue inspections, overdue hire returns, batteries due
    retirement, and approved shows that no longer pass their gate.
    """
    day = parse_date(as_of, "as_of")
    unit_counts = {status: 0 for status in UNIT_STATUSES}
    fleet_value = 0
    maintenance_value = 0
    total_flight_minutes = 0
    for row in conn.execute(
        "SELECT status, purchase_cost_cents, flight_minutes FROM drone_units"
    ).fetchall():
        unit_counts[str(row["status"])] += 1
        total_flight_minutes += int(row["flight_minutes"])
        if row["status"] != "retired":
            fleet_value += int(row["purchase_cost_cents"])
        if row["status"] == "maintenance":
            maintenance_value += int(row["purchase_cost_cents"])
    show_counts = {status: 0 for status in SHOW_STATUSES}
    for row in conn.execute("SELECT status FROM drone_shows").fetchall():
        show_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM drone_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM drone_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM drone_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for pilot in list_pilots(conn):
        state = _licence_state(pilot, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(pilot["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": pilot["code"],
                        "person_code": pilot["person_code"],
                        "licence_class": pilot["licence_class"],
                        "expires_on": pilot["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    inspections = inspection_report(conn, as_of=day.isoformat())
    batteries = battery_report(conn)
    hires_out: list[dict[str, Any]] = []
    overdue_hires: list[dict[str, Any]] = []
    live_fee = 0
    live_deposit = 0
    for hire in list_hires(conn):
        if hire["status"] in LIVE_HIRE_STATUSES:
            live_fee += int(hire["fee_cents"])
            live_deposit += int(hire["deposit_cents"])
        if hire["status"] == "out":
            hires_out.append(hire)
            if parse_date(str(hire["ends_on"])) < day:
                overdue_hires.append(
                    {**hire, "days_overdue": (day - parse_date(str(hire["ends_on"]))).days}
                )
    not_ready: list[dict[str, Any]] = []
    approved_blocked: list[dict[str, Any]] = []
    for show in list_shows(conn):
        if show["status"] not in LIVE_SHOW_STATUSES:
            continue
        gate = readiness(conn, str(show["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "show_code": show["code"],
                "status": show["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if show["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + inspections["overdue_count"]
        + len(overdue_hires)
        + batteries["retirement_due_count"]
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "unit_counts": unit_counts,
        "fleet_count": sum(unit_counts.values()) - unit_counts["retired"],
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "total_flight_minutes": total_flight_minutes,
        "total_flight_hours_x10": flight_hours_x10(total_flight_minutes),
        "show_counts": show_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_licences": expiring,
        "expiring_licence_count": len(expiring),
        "expired_licence_count": expired_count,
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "due_soon_inspection_count": inspections["due_soon_count"],
        "battery_counts": batteries["counts"],
        "battery_live_count": batteries["live_count"],
        "battery_value_cents": batteries["live_value_cents"],
        "battery_average_health_pct_x10": batteries["average_health_pct_x10"],
        "battery_average_charge_pct_x10": batteries["average_charge_pct_x10"],
        "battery_retirement_due_count": batteries["retirement_due_count"],
        "battery_low_charge_count": batteries["low_charge_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "shows_not_ready": not_ready,
        "shows_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }
