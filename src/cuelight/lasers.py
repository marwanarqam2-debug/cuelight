"""Laser effects: units, certified people, shows, cues and safety gates.

A laser show is not a cue list with a warning label. It is a set of
projectors with known output, a named Laser Safety Officer (LSO)
whose certification is current, measured exposure at the places
people actually sit and stand, pre-show checks that passed, and an
approval signed by somebody other than the LSO. This module enforces
that chain, and keeps the money exact in integer cents.

House exposure model (simplified, stated as such)
-------------------------------------------------
Beam divergence is a house constant of 1.0 mrad
(``DIVERGENCE_MRAD_X10 = 10``) with a 3 mm exit aperture, so the
beam diameter at distance ``d`` metres is ``3 + d`` millimetres.
Irradiance is power over the circular beam area:
``power_mw * 1000 / (pi * (diameter_mm / 20) ** 2)`` microwatts per
square centimetre. Distances are stored in tenths of a metre so
they stay integer-exact; the physics uses floats internally and
rounds half up to whole microwatts for every stored or compared
value. This is a planning model, not a substitute for measurement:
approval still demands a passing measurement per cue.

House exposure limits (microwatts per square centimetre) are
``LIMIT_AUDIENCE_UW_CM2 = 2500`` (the 2.5 mW/cm2 visible-CW MPE
figure), ``LIMIT_PERFORMER_UW_CM2 = 2500`` and
``LIMIT_STAGE_UW_CM2 = 10000``. An exclusion zone has no limit:
the beam must never enter it, so any measured irradiance above
zero there fails. The nominal ocular hazard distance (NOHD) of a
unit is the distance at which its maximum power falls to the
audience limit, rounded up to tenths of a metre.

Rules are enforced, not merely recorded:

* a **unit** is class 3R, 3B or 4 with a wavelength and a maximum
  power. It walks ``active -> maintenance -> active`` under
  maintenance and hire damage, with ``retired`` terminal. A unit
  in maintenance or retired takes no cues and no hires;
* **operators** are active people certified as ``lso`` or
  ``operator`` for a stated window (expiry strictly after
  certification). Suspension is immediate; an expired or suspended
  certification counts for nothing at assessment, approval or
  readiness. The LSO named on a show must hold an active,
  unexpired ``lso`` record -- operating a desk does not make
  anybody the safety officer;
* a **show** belongs to a production and walks
  ``draft -> risk_assessed -> approved``, with ``retired`` from any
  live state. Risk assessment requires the LSO above, at least one
  cue and at least one zone. Approval requires the readiness gate
  below with no blockers, and the approver must not be the LSO
  (separation of duties, compared by name). An approved show is
  frozen: no new cues or zones. A failing measurement, a failing
  check or a critical incident drops it back to ``risk_assessed``
  at once -- approval never survives contrary evidence;
* **cues** run on active units at or under the unit's maximum
  power, with unique sequence numbers that must be contiguous from
  1 before approval. A cue may target the audience only when the
  show enables audience scanning, and a static beam (dwell above
  zero, or a unit that cannot scan) into the audience is refused
  outright, scanning flag or not;
* **zones** name where people are and the closest the beam gets,
  in tenths of a metre. Readiness computes every cue's irradiance
  at the nearest audience zone live; an audience-facing cue over
  the audience limit there blocks approval;
* **measurements** pass at or under their limit (the house limit
  for the zone or cue target unless a stricter instrument limit is
  recorded; an exclusion zone passes only at zero). The latest
  measurement per cue governs: every cue needs a latest passing
  measurement, at or under the house limit, before approval;
* **checks** are the five pre-show kinds -- pre-show, alignment,
  scan-fail, interlock and e-stop. Performance readiness requires
  the latest check of every kind for that performance to pass;
* **incidents** walk ``open -> under_review -> resolved``.
  Open or under-review incidents on the show, or on a unit its
  cues use, block approval; critical incidents drop an approved
  show; resolution needs a resolver who is not the reporter;
* **maintenance** walks ``scheduled -> in_progress -> done`` with
  a cancelled branch. Starting a repair or alignment takes an
  active unit into ``maintenance``; finishing (or cancelling) the
  last in-progress job returns it to ``active``. Completed costs
  accumulate per unit and per kind in exact cents; estimates never
  count as spend. A unit with no completed scan-fail calibration
  inside 180 days is overdue, and overdue calibration blocks
  approval of any show using that unit;
* **hires** book a unit out and back. Overlapping live hires of
  one unit are refused, as are hires of maintenance or retired
  units. Returning a unit damaged auto-files a medium incident in
  the actor's name and sends the unit to maintenance. Fees and
  deposits total in exact cents; units out past their return date
  surface in the digest.

Reports cover per-show readiness (blockers and warnings: cues over
80% of unit maximum, measurements within 10% of their limit,
certification or calibration running out inside 30 days),
per-performance readiness, the calibration report, and a digest of
fleet value, maintenance spend, open incidents, expiring
certifications, overdue calibrations and hires.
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

LASER_CLASSES = ("3R", "3B", "4")
UNIT_STATUSES = ("active", "maintenance", "retired")
OPERATOR_ROLES = ("lso", "operator")
OPERATOR_STATUSES = ("active", "suspended", "expired")
SHOW_STATUSES = ("draft", "risk_assessed", "approved", "retired")
LIVE_SHOW_STATUSES = ("draft", "risk_assessed", "approved")
CUE_EFFECTS = ("beam", "fan", "tunnel", "liquid_sky", "cone", "other")
CUE_TARGET_ZONES = ("stage", "above_audience", "audience", "other")
ZONE_KINDS = ("audience", "stage", "performer", "exclusion")
CHECK_KINDS = ("pre_show", "alignment", "scan_fail_test", "interlock_test", "e_stop_test")
CHECK_RESULTS = ("pass", "fail")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
MAINTENANCE_KINDS = (
    "alignment",
    "optics_clean",
    "scan_fail_calibration",
    "repair",
    "inspection",
)
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
UNIT_DOWN_KINDS = ("repair", "alignment")
HIRE_STATUSES = ("booked", "out", "returned", "cancelled")
LIVE_HIRE_STATUSES = ("booked", "out")
HIRE_CONDITIONS = ("good", "worn", "damaged")

DIVERGENCE_MRAD_X10 = 10
EXIT_APERTURE_MM = 3
LIMIT_AUDIENCE_UW_CM2 = 2500
LIMIT_PERFORMER_UW_CM2 = 2500
LIMIT_STAGE_UW_CM2 = 10000
ZONE_LIMITS_UW_CM2: dict[str, int | None] = {
    "audience": LIMIT_AUDIENCE_UW_CM2,
    "performer": LIMIT_PERFORMER_UW_CM2,
    "stage": LIMIT_STAGE_UW_CM2,
    "exclusion": None,
}
TARGET_LIMITS_UW_CM2 = {
    "stage": LIMIT_STAGE_UW_CM2,
    "above_audience": LIMIT_AUDIENCE_UW_CM2,
    "audience": LIMIT_AUDIENCE_UW_CM2,
    "other": LIMIT_AUDIENCE_UW_CM2,
}
CALIBRATION_INTERVAL_DAYS = 180
WARNING_WINDOW_DAYS = 30
MAX_VALUE_CENTS = 100_000_000


# ------------------------------------------------------------------ physics


def beam_diameter_mm(distance_m_x10: int) -> float:
    """Beam diameter in millimetres at a distance in tenths of a metre.

    ``EXIT_APERTURE_MM`` at the aperture, growing by the house
    divergence of 1.0 mrad: one millimetre per metre travelled.
    """
    bounded_int(distance_m_x10, "distance_m_x10", minimum=0, maximum=10_000_000)
    return EXIT_APERTURE_MM + (distance_m_x10 / 10) * (DIVERGENCE_MRAD_X10 / 10)


def irradiance_uw_cm2(power_mw: int, distance_m_x10: int) -> int:
    """Irradiance in uW/cm2, rounded half up to a whole number.

    Power over the circular beam area at that distance. Half-up
    (not banker's) rounding, matching the money helpers, so a value
    landing exactly on a limit boundary is judged the same way
    everywhere it is compared.
    """
    bounded_int(power_mw, "power_mw", minimum=0, maximum=100_000_000)
    diameter = beam_diameter_mm(distance_m_x10)
    area_cm2 = math.pi * (diameter / 20) ** 2
    return math.floor(power_mw * 1000 / area_cm2 + 0.5)


def required_distance_m_x10(power_mw: int, limit_uw_cm2: int) -> int:
    """Closest distance (tenths of a metre) at or under a limit.

    Inverts the irradiance model and rounds up to the next tenth,
    so the returned distance always satisfies the limit. Zero power
    needs no distance at all.
    """
    bounded_int(power_mw, "power_mw", minimum=0, maximum=100_000_000)
    bounded_int(limit_uw_cm2, "limit_uw_cm2", minimum=1, maximum=100_000_000)
    if power_mw == 0:
        return 0
    area_cm2 = power_mw * 1000 / limit_uw_cm2
    diameter_mm = 20 * math.sqrt(area_cm2 / math.pi)
    distance_m = diameter_mm - EXIT_APERTURE_MM
    if distance_m <= 0:
        return 0
    return math.ceil(distance_m * 10 - 1e-9)


def nohd_m_x10(max_power_mw: int) -> int:
    """Nominal ocular hazard distance against the audience limit."""
    return required_distance_m_x10(max_power_mw, LIMIT_AUDIENCE_UW_CM2)


# ----------------------------------------------------------------- fetchers


def _unit_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM laser_units WHERE code = ?",
        (clean_code(code, "unit code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser unit {code} not found", code="laser_unit_not_found")
    return dict(row)


def _operator_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM laser_operators o"
        " JOIN people pe ON pe.id = o.person_id WHERE o.code = ?",
        (clean_code(code, "operator code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser operator {code} not found", code="laser_operator_not_found")
    return dict(row)


def _show_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT s.*, pr.code AS production_code, pr.status AS production_status,"
        " lso.code AS lso_code, lso.name AS lso_name FROM laser_shows s"
        " JOIN productions pr ON pr.id = s.production_id"
        " LEFT JOIN people lso ON lso.id = s.lso_person_id WHERE s.code = ?",
        (clean_code(code, "show code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser show {code} not found", code="laser_show_not_found")
    view = dict(row)
    view["audience_scanning"] = bool(view["audience_scanning"])
    return view


def _cue_record(conn: sqlite3.Connection, cue_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, s.code AS show_code, u.code AS unit_code,"
        " u.max_power_mw AS unit_max_power_mw, u.scan_capable AS unit_scan_capable,"
        " u.status AS unit_status FROM laser_cues c"
        " JOIN laser_shows s ON s.id = c.show_id"
        " JOIN laser_units u ON u.id = c.unit_id WHERE c.id = ?",
        (cue_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser cue #{cue_id} not found", code="laser_cue_not_found")
    return _cue_view(dict(row))


def _zone_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT z.*, s.code AS show_code FROM laser_zones z"
        " JOIN laser_shows s ON s.id = z.show_id WHERE z.code = ?",
        (clean_code(code, "zone code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser zone {code} not found", code="laser_zone_not_found")
    return _zone_view(dict(row))


def _measurement_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, s.code AS show_code, c.sequence AS cue_sequence,"
        " z.code AS zone_code, z.kind AS zone_kind FROM laser_measurements m"
        " JOIN laser_shows s ON s.id = m.show_id"
        " LEFT JOIN laser_cues c ON c.id = m.cue_id"
        " LEFT JOIN laser_zones z ON z.id = m.zone_id WHERE m.code = ?",
        (clean_code(code, "measurement code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"laser measurement {code} not found", code="laser_measurement_not_found"
        )
    return _measurement_view(dict(row))


def _check_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, s.code AS show_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM laser_checks k"
        " JOIN laser_shows s ON s.id = k.show_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE k.code = ?",
        (clean_code(code, "check code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser check {code} not found", code="laser_check_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, s.code AS show_code, u.code AS unit_code"
        " FROM laser_incidents i"
        " LEFT JOIN laser_shows s ON s.id = i.show_id"
        " LEFT JOIN laser_units u ON u.id = i.unit_id WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser incident {code} not found", code="laser_incident_not_found")
    return dict(row)


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, u.code AS unit_code, u.status AS unit_status"
        " FROM laser_maintenance m JOIN laser_units u ON u.id = m.unit_id"
        " WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"laser maintenance {code} not found", code="laser_maintenance_not_found"
        )
    return dict(row)


def _hire_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, u.code AS unit_code, u.status AS unit_status"
        " FROM laser_hires h JOIN laser_units u ON u.id = h.unit_id"
        " WHERE h.code = ?",
        (clean_code(code, "hire code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"laser hire {code} not found", code="laser_hire_not_found")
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
            f"laser show {show['code']} is retired; no new {what}", code="laser_show_retired"
        )


def _refuse_frozen_show(show: dict[str, Any], what: str) -> None:
    """Approved shows are frozen; retired shows take nothing new."""
    _refuse_retired_show(show, what)
    if show["status"] == "approved":
        raise StateError(
            f"laser show {show['code']} is approved and frozen; no new {what}",
            code="laser_show_approved",
        )


def _drop_approved_show(
    conn: sqlite3.Connection, actor: str, show: dict[str, Any], reason: str
) -> bool:
    """Drop an approved show back to risk_assessed; call inside mutate."""
    if show["status"] != "approved":
        return False
    conn.execute(
        "UPDATE laser_shows SET status = 'risk_assessed', approved_by = '' WHERE id = ?",
        (show["id"],),
    )
    audit.record(
        conn,
        actor,
        "lasers.show_unapproved",
        "laser_show",
        int(show["id"]),
        {"code": show["code"], "reason": reason, "was_approved_by": show["approved_by"]},
    )
    return True


_EXISTS_CODES = {
    "laser_units": "laser_unit_exists",
    "laser_operators": "laser_operator_exists",
    "laser_shows": "laser_show_exists",
    "laser_zones": "laser_zone_exists",
    "laser_measurements": "laser_measurement_exists",
    "laser_checks": "laser_check_exists",
    "laser_incidents": "laser_incident_exists",
    "laser_maintenance": "laser_maintenance_exists",
    "laser_hires": "laser_hire_exists",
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
        " FROM laser_maintenance WHERE unit_id = ? AND status = 'done'"
        " GROUP BY kind",
        (unit_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def _last_calibration_on(conn: sqlite3.Connection, unit_id: int) -> date | None:
    row = conn.execute(
        "SELECT MAX(completed_on) AS last_on FROM laser_maintenance"
        " WHERE unit_id = ? AND kind = 'scan_fail_calibration' AND status = 'done'",
        (unit_id,),
    ).fetchone()
    if row is None or row["last_on"] is None:
        return None
    return parse_date(str(row["last_on"]), "completed_on")


def calibration_due_on(conn: sqlite3.Connection, unit_id: int) -> date | None:
    """Date the current scan-fail calibration runs out, if ever done."""
    last = _last_calibration_on(conn, unit_id)
    if last is None:
        return None
    return last + timedelta(days=CALIBRATION_INTERVAL_DAYS)


def _unit_view(conn: sqlite3.Connection, unit: dict[str, Any]) -> dict[str, Any]:
    view = dict(unit)
    view["scan_capable"] = bool(view["scan_capable"])
    view["nohd_m_x10"] = nohd_m_x10(int(view["max_power_mw"]))
    total, by_kind = _maintenance_totals(conn, int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    last = _last_calibration_on(conn, int(view["id"]))
    due = calibration_due_on(conn, int(view["id"]))
    view["last_calibration_on"] = last.isoformat() if last is not None else None
    view["calibration_due_on"] = due.isoformat() if due is not None else None
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM laser_incidents WHERE unit_id = ?"
        " AND status IN ('open', 'under_review')",
        (view["id"],),
    ).fetchone()
    view["open_incident_count"] = int(row["n"])
    return view


def add_unit(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    laser_class: str,
    wavelength_nm: int,
    max_power_mw: int,
    scan_capable: bool = True,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one laser unit, active and ready to cue or hire."""
    actor = require_actor(actor)
    unit_code = clean_code(code, "unit code")
    choice(laser_class, LASER_CLASSES, "laser_class")
    bounded_int(wavelength_nm, "wavelength_nm", minimum=380, maximum=1400)
    bounded_int(max_power_mw, "max_power_mw", minimum=1, maximum=100_000)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        _unique_code(conn, "laser_units", unit_code, "laser unit")
        cursor = conn.execute(
            "INSERT INTO laser_units (code, name, laser_class, wavelength_nm,"
            " max_power_mw, scan_capable, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                unit_code,
                clean_text(name, "name"),
                laser_class,
                wavelength_nm,
                max_power_mw,
                int(scan_capable),
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.unit_add",
            "laser_unit",
            int(cursor.lastrowid or 0),
            {"code": unit_code, "laser_class": laser_class, "max_power_mw": max_power_mw},
        )
    return get_unit(conn, unit_code)


def get_unit(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One unit with NOHD, maintenance spend and calibration state."""
    return _unit_view(conn, _unit_record(conn, code))


def list_units(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    laser_class: str | None = None,
) -> list[dict[str, Any]]:
    """Units by code, optionally filtered."""
    if status is not None:
        choice(status, UNIT_STATUSES, "status")
    if laser_class is not None:
        choice(laser_class, LASER_CLASSES, "laser_class")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if laser_class is not None:
        clauses.append("laser_class = ?")
        params.append(laser_class)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM laser_units {where} ORDER BY code", params).fetchall()
    return [get_unit(conn, str(row["code"])) for row in rows]


def retire_unit(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a unit; retirement is terminal.

    A unit out on hire or with maintenance in progress cannot be
    retired from under the people holding it: bring it home and
    finish or cancel the work first.
    """
    actor = require_actor(actor)
    unit = _unit_record(conn, code)
    if unit["status"] == "retired":
        raise StateError(f"laser unit {unit['code']} is already retired", code="no_change")
    out = conn.execute(
        "SELECT code FROM laser_hires WHERE unit_id = ? AND status = 'out' ORDER BY code",
        (unit["id"],),
    ).fetchone()
    if out is not None:
        raise StateError(
            f"laser unit {unit['code']} is out on hire {out['code']}",
            code="laser_unit_on_hire",
        )
    working = conn.execute(
        "SELECT code FROM laser_maintenance WHERE unit_id = ?"
        " AND status = 'in_progress' ORDER BY code",
        (unit["id"],),
    ).fetchone()
    if working is not None:
        raise StateError(
            f"laser unit {unit['code']} has maintenance {working['code']} in progress",
            code="laser_unit_in_maintenance",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_units SET status = 'retired' WHERE id = ?", (unit["id"],))
        audit.record(
            conn,
            actor,
            "lasers.unit_retire",
            "laser_unit",
            int(unit["id"]),
            {"code": unit["code"], "from": unit["status"]},
        )
    return get_unit(conn, code)


# ---------------------------------------------------------------- operators


def _certification_state(operator: dict[str, Any], as_of: date) -> str:
    """``current``, ``suspended``, ``expired`` or ``not_yet_valid``."""
    if operator["status"] == "suspended":
        return "suspended"
    if operator["status"] == "expired" or parse_date(str(operator["expires_on"])) < as_of:
        return "expired"
    if parse_date(str(operator["certified_on"])) > as_of:
        return "not_yet_valid"
    return "current"


def add_operator(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    person_code: str,
    role: str = "operator",
    certified_on: str,
    expires_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Certify one active person as LSO or operator for a window."""
    actor = require_actor(actor)
    operator_code = clean_code(code, "operator code")
    choice(role, OPERATOR_ROLES, "role")
    certified = parse_date(certified_on, "certified_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= certified:
        raise ValidationError("expires_on must be after certified_on", code="certification_window")
    person = _active_person(conn, person_code, "operator")
    with mutate(conn):
        _unique_code(conn, "laser_operators", operator_code, "laser operator")
        clash = conn.execute(
            "SELECT code FROM laser_operators WHERE person_id = ? AND role = ?",
            (person["id"], role),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds a {role} certification ({clash['code']})",
                code="laser_operator_exists",
            )
        cursor = conn.execute(
            "INSERT INTO laser_operators (code, person_id, role, certified_on,"
            " expires_on, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                operator_code,
                person["id"],
                role,
                certified.isoformat(),
                expires.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.operator_add",
            "laser_operator",
            int(cursor.lastrowid or 0),
            {"code": operator_code, "person": person["code"], "role": role},
        )
    return get_operator(conn, operator_code)


def get_operator(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One certification with its person resolved."""
    return _operator_record(conn, code)


def list_operators(
    conn: sqlite3.Connection,
    *,
    person_code: str | None = None,
    role: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Certifications by code, optionally filtered."""
    if role is not None:
        choice(role, OPERATOR_ROLES, "role")
    if status is not None:
        choice(status, OPERATOR_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if person_code is not None:
        clauses.append("o.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if role is not None:
        clauses.append("o.role = ?")
        params.append(role)
    if status is not None:
        clauses.append("o.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM laser_operators o"
        f" JOIN people pe ON pe.id = o.person_id {where} ORDER BY o.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def suspend_operator(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Suspend a certification at once; it counts for nothing."""
    actor = require_actor(actor)
    operator = _operator_record(conn, code)
    if operator["status"] == "suspended":
        raise StateError(
            f"laser operator {operator['code']} is already suspended", code="no_change"
        )
    if operator["status"] == "expired":
        raise StateError(
            f"laser operator {operator['code']} is expired", code="laser_operator_expired"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE laser_operators SET status = 'suspended' WHERE id = ?", (operator["id"],)
        )
        audit.record(
            conn,
            actor,
            "lasers.operator_suspend",
            "laser_operator",
            int(operator["id"]),
            {"code": operator["code"], "person": operator["person_code"]},
        )
    return get_operator(conn, code)


def reactivate_operator(
    conn: sqlite3.Connection, actor: str, code: str, *, as_of: str
) -> dict[str, Any]:
    """Reactivate a suspended certification still inside its window.

    A certification whose window has closed is marked ``expired``
    instead of revived: recertification is a new record, not a
    status flip.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    operator = _operator_record(conn, code)
    if operator["status"] == "active" and _certification_state(operator, day) == "current":
        raise StateError(f"laser operator {operator['code']} is already active", code="no_change")
    if parse_date(str(operator["expires_on"])) < day:
        with mutate(conn):
            conn.execute(
                "UPDATE laser_operators SET status = 'expired' WHERE id = ?", (operator["id"],)
            )
            audit.record(
                conn,
                actor,
                "lasers.operator_expire",
                "laser_operator",
                int(operator["id"]),
                {"code": operator["code"], "as_of": day.isoformat()},
            )
        raise StateError(
            f"laser operator {operator['code']} expired {operator['expires_on']};"
            " recertification is a new record",
            code="laser_operator_expired",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_operators SET status = 'active' WHERE id = ?", (operator["id"],))
        audit.record(
            conn,
            actor,
            "lasers.operator_reactivate",
            "laser_operator",
            int(operator["id"]),
            {"code": operator["code"], "as_of": day.isoformat()},
        )
    return get_operator(conn, code)


def _lso_record(conn: sqlite3.Connection, person_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM laser_operators o"
        " JOIN people pe ON pe.id = o.person_id"
        " WHERE o.person_id = ? AND o.role = 'lso'",
        (person_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _lso_blockers(
    conn: sqlite3.Connection, show: dict[str, Any], as_of: date
) -> list[dict[str, str]]:
    """Why the show's LSO does not currently count, if they do not."""
    if show["lso_person_id"] is None:
        return [{"code": "no_lso", "message": "no Laser Safety Officer assigned"}]
    record = _lso_record(conn, int(show["lso_person_id"]))
    if record is None:
        return [
            {
                "code": "lso_uncertified",
                "message": f"LSO {show['lso_code']} holds no lso certification",
            }
        ]
    state = _certification_state(record, as_of)
    if state != "current":
        return [
            {
                "code": f"lso_{state}",
                "message": (
                    f"LSO {record['person_code']} certification is {state}"
                    f" (expires {record['expires_on']})"
                ),
            }
        ]
    if record["person_status"] != "active":
        return [
            {
                "code": "lso_inactive",
                "message": f"LSO {record['person_code']} is inactive",
            }
        ]
    return []


# -------------------------------------------------------------------- shows


def add_show(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    audience_scanning: bool = False,
    lso_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Open a laser show in draft for one production."""
    actor = require_actor(actor)
    show_code = clean_code(code, "show code")
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    lso_id: int | None = None
    lso_label: str | None = None
    if lso_code is not None:
        lso = _active_person(conn, lso_code, "LSO")
        lso_id = int(lso["id"])
        lso_label = str(lso["code"])
    with mutate(conn):
        _unique_code(conn, "laser_shows", show_code, "laser show")
        cursor = conn.execute(
            "INSERT INTO laser_shows (code, production_id, title, lso_person_id,"
            " audience_scanning, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                show_code,
                production["id"],
                clean_text(title, "title"),
                lso_id,
                int(audience_scanning),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.show_add",
            "laser_show",
            int(cursor.lastrowid or 0),
            {
                "code": show_code,
                "production": production["code"],
                "audience_scanning": audience_scanning,
                "lso": lso_label,
            },
        )
    return get_show(conn, show_code)


def get_show(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One show with its cues, zones and gate counts."""
    show = _show_record(conn, code)
    show["cues"] = list_cues(conn, show_code=str(show["code"]))
    show["zones"] = list_zones(conn, show_code=str(show["code"]))
    show["cue_count"] = len(show["cues"])
    show["zone_count"] = len(show["zones"])
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM laser_incidents WHERE show_id = ?"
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
    rows = conn.execute(f"SELECT code FROM laser_shows {where} ORDER BY code", params).fetchall()
    return [get_show(conn, str(row["code"])) for row in rows]


def set_show_lso(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    person_code: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Name the show's Laser Safety Officer.

    The person must hold an ``lso`` certification record; with
    ``as_of`` it must also be current on that date. Assessment,
    approval and readiness re-check currency on their own dates
    either way. An approved show's LSO cannot be swapped under its
    approval.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of") if as_of is not None else None
    show = _show_record(conn, code)
    _refuse_frozen_show(show, "LSO changes")
    person = _active_person(conn, person_code, "LSO")
    record = _lso_record(conn, int(person["id"]))
    if record is None:
        raise StateError(f"{person['code']} holds no lso certification", code="lso_uncertified")
    if day is not None:
        state = _certification_state(record, day)
        if state != "current":
            raise StateError(
                f"LSO {person['code']} certification is {state} on {day.isoformat()}"
                f" (expires {record['expires_on']})",
                code=f"lso_{state}",
            )
    if show["lso_person_id"] == person["id"]:
        raise StateError(f"{person['code']} is already LSO of {show['code']}", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE laser_shows SET lso_person_id = ? WHERE id = ?",
            (person["id"], show["id"]),
        )
        audit.record(
            conn,
            actor,
            "lasers.show_lso",
            "laser_show",
            int(show["id"]),
            {"code": show["code"], "lso": person["code"], "was": show["lso_code"]},
        )
    return get_show(conn, code)


def assess_show(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Move a draft show to risk_assessed, prerequisites enforced.

    The LSO must be certified and current on ``as_of``, and the
    show must have at least one cue and one zone to assess. A show
    dropped back to ``risk_assessed`` by later evidence is already
    assessed; it goes through approval again, not assessment.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    show = _show_record(conn, code)
    if show["status"] == "risk_assessed":
        raise StateError(f"laser show {show['code']} is already risk assessed", code="no_change")
    _refuse_frozen_show(show, "assessment")
    blockers = _lso_blockers(conn, show, day)
    cues = list_cues(conn, show_code=str(show["code"]))
    zones = list_zones(conn, show_code=str(show["code"]))
    if not cues:
        blockers.append({"code": "no_cues", "message": "no cues to assess"})
    if not zones:
        blockers.append({"code": "no_zones", "message": "no zones to assess"})
    if blockers:
        reasons = "; ".join(blocker["message"] for blocker in blockers)
        raise StateError(
            f"laser show {show['code']} cannot be risk assessed: {reasons}",
            code="laser_show_not_assessable",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_shows SET status = 'risk_assessed' WHERE id = ?", (show["id"],))
        audit.record(
            conn,
            actor,
            "lasers.show_assess",
            "laser_show",
            int(show["id"]),
            {"code": show["code"], "as_of": day.isoformat(), "lso": show["lso_code"]},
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
    otherwise) must not be the LSO -- the person who assessed the
    risk does not sign it off.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    signer = clean_text(approver, "approver") if approver is not None else actor
    show = _show_record(conn, code)
    if show["status"] == "approved":
        raise StateError(f"laser show {show['code']} is already approved", code="no_change")
    if show["status"] != "risk_assessed":
        raise StateError(
            f"laser show {show['code']} is {show['status']};"
            " only a risk-assessed show can be approved",
            code="laser_show_not_assessed",
        )
    if show["lso_name"] is not None and signer.casefold() == str(show["lso_name"]).casefold():
        raise StateError(
            f"approver {signer} is the LSO of {show['code']};" " approval needs a second person",
            code="approver_is_lso",
        )
    report = readiness(conn, str(show["code"]), as_of=day.isoformat())
    if report["blockers"]:
        reasons = "; ".join(blocker["message"] for blocker in report["blockers"])
        raise StateError(
            f"laser show {show['code']} is not ready to approve: {reasons}",
            code="laser_show_not_ready",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE laser_shows SET status = 'approved', approved_by = ? WHERE id = ?",
            (signer, show["id"]),
        )
        audit.record(
            conn,
            actor,
            "lasers.show_approve",
            "laser_show",
            int(show["id"]),
            {"code": show["code"], "as_of": day.isoformat(), "approved_by": signer},
        )
    return get_show(conn, code)


def retire_show(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a show from any live state; retirement is terminal."""
    actor = require_actor(actor)
    show = _show_record(conn, code)
    if show["status"] == "retired":
        raise StateError(f"laser show {show['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE laser_shows SET status = 'retired', approved_by = '' WHERE id = ?",
            (show["id"],),
        )
        audit.record(
            conn,
            actor,
            "lasers.show_retire",
            "laser_show",
            int(show["id"]),
            {"code": show["code"], "from": show["status"]},
        )
    return get_show(conn, code)


# --------------------------------------------------------------------- cues


def _cue_view(view: dict[str, Any]) -> dict[str, Any]:
    view["unit_scan_capable"] = bool(view["unit_scan_capable"])
    view["static_beam"] = int(view["dwell_ms"]) > 0 or not view["unit_scan_capable"]
    view["house_limit_uw_cm2"] = TARGET_LIMITS_UW_CM2[str(view["target_zone"])]
    view["nohd_m_x10"] = required_distance_m_x10(int(view["power_mw"]), LIMIT_AUDIENCE_UW_CM2)
    return view


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    *,
    show_code: str,
    unit_code: str,
    sequence: int,
    description: str,
    effect: str,
    power_mw: int,
    scan_angle_deg: int = 30,
    dwell_ms: int = 0,
    target_zone: str = "stage",
    notes: str = "",
) -> dict[str, Any]:
    """Add one cue to a draft or risk-assessed show.

    The unit must be active and the cue power at or under its
    maximum. Audience targeting needs the show's audience-scanning
    flag, and a static beam into the audience is refused even then.
    """
    actor = require_actor(actor)
    choice(effect, CUE_EFFECTS, "effect")
    choice(target_zone, CUE_TARGET_ZONES, "target_zone")
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    bounded_int(power_mw, "power_mw", minimum=1, maximum=100_000)
    bounded_int(scan_angle_deg, "scan_angle_deg", minimum=1, maximum=180)
    bounded_int(dwell_ms, "dwell_ms", minimum=0, maximum=3_600_000)
    show = _show_record(conn, show_code)
    _refuse_frozen_show(show, "cues")
    unit = _unit_record(conn, unit_code)
    if unit["status"] != "active":
        raise StateError(
            f"laser unit {unit['code']} is {unit['status']}; cues need an active unit",
            code="laser_unit_not_active",
        )
    if power_mw > int(unit["max_power_mw"]):
        raise ValidationError(
            f"power_mw {power_mw} exceeds unit {unit['code']}"
            f" maximum {unit['max_power_mw']} mW",
            code="cue_power_over_max",
        )
    if target_zone == "audience":
        if not show["audience_scanning"]:
            raise StateError(
                f"laser show {show['code']} does not enable audience scanning",
                code="audience_scanning_off",
            )
        if dwell_ms > 0 or not unit["scan_capable"]:
            raise StateError(
                "a static beam into the audience is refused:"
                f" dwell {dwell_ms} ms, unit scan_capable={bool(unit['scan_capable'])}",
                code="static_audience_beam",
            )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM laser_cues WHERE show_id = ? AND sequence = ?",
            (show["id"], sequence),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"laser show {show['code']} already has cue sequence {sequence}",
                code="laser_cue_exists",
            )
        cursor = conn.execute(
            "INSERT INTO laser_cues (show_id, unit_id, sequence, description,"
            " effect, power_mw, scan_angle_deg, dwell_ms, target_zone, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                show["id"],
                unit["id"],
                sequence,
                clean_text(description, "description"),
                effect,
                power_mw,
                scan_angle_deg,
                dwell_ms,
                target_zone,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.cue_add",
            "laser_cue",
            int(cursor.lastrowid or 0),
            {
                "show": show["code"],
                "unit": unit["code"],
                "sequence": sequence,
                "power_mw": power_mw,
                "target_zone": target_zone,
            },
        )
    return _cue_record(conn, int(cursor.lastrowid or 0))


def list_cues(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    unit_code: str | None = None,
) -> list[dict[str, Any]]:
    """Cues by show and sequence, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("c.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if unit_code is not None:
        clauses.append("c.unit_id = ?")
        params.append(_unit_record(conn, unit_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.*, s.code AS show_code, u.code AS unit_code,"
        " u.max_power_mw AS unit_max_power_mw, u.scan_capable AS unit_scan_capable,"
        " u.status AS unit_status FROM laser_cues c"
        " JOIN laser_shows s ON s.id = c.show_id"
        f" JOIN laser_units u ON u.id = c.unit_id {where}"
        " ORDER BY s.code, c.sequence",
        params,
    ).fetchall()
    return [_cue_view(dict(row)) for row in rows]


# -------------------------------------------------------------------- zones


def _zone_view(view: dict[str, Any]) -> dict[str, Any]:
    view["house_limit_uw_cm2"] = ZONE_LIMITS_UW_CM2[str(view["kind"])]
    return view


def add_zone(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_code: str,
    name: str,
    kind: str,
    min_distance_m_x10: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Name one exposure zone of a show, closest distance in tenths."""
    actor = require_actor(actor)
    zone_code = clean_code(code, "zone code")
    choice(kind, ZONE_KINDS, "kind")
    bounded_int(min_distance_m_x10, "min_distance_m_x10", minimum=0, maximum=10_000_000)
    show = _show_record(conn, show_code)
    _refuse_frozen_show(show, "zones")
    with mutate(conn):
        _unique_code(conn, "laser_zones", zone_code, "laser zone")
        cursor = conn.execute(
            "INSERT INTO laser_zones (code, show_id, name, kind,"
            " min_distance_m_x10, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                zone_code,
                show["id"],
                clean_text(name, "name"),
                kind,
                min_distance_m_x10,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.zone_add",
            "laser_zone",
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
        "SELECT z.*, s.code AS show_code FROM laser_zones z"
        f" JOIN laser_shows s ON s.id = z.show_id {where}"
        " ORDER BY s.code, z.kind, z.min_distance_m_x10, z.code",
        params,
    ).fetchall()
    return [_zone_view(dict(row)) for row in rows]


# ------------------------------------------------------------- measurements


def _measurement_view(view: dict[str, Any]) -> dict[str, Any]:
    if view.get("zone_kind") == "exclusion":
        # No limit exists to be under: the beam must not be there.
        view["passed"] = int(view["irradiance_uw_cm2"]) == 0
    else:
        view["passed"] = int(view["irradiance_uw_cm2"]) <= int(view["limit_uw_cm2"])
    return view


def _latest_measurement_for_cue(conn: sqlite3.Connection, cue_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT m.*, s.code AS show_code, c.sequence AS cue_sequence,"
        " z.code AS zone_code, z.kind AS zone_kind FROM laser_measurements m"
        " JOIN laser_shows s ON s.id = m.show_id"
        " LEFT JOIN laser_cues c ON c.id = m.cue_id"
        " LEFT JOIN laser_zones z ON z.id = m.zone_id"
        " WHERE m.cue_id = ? ORDER BY m.measured_on DESC, m.id DESC LIMIT 1",
        (cue_id,),
    ).fetchone()
    return _measurement_view(dict(row)) if row is not None else None


def add_measurement(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    show_code: str,
    measured_on: str,
    measured_by: str,
    irradiance_uw_cm2_value: int,
    cue_sequence: int | None = None,
    zone_code: str | None = None,
    limit_uw_cm2: int | None = None,
    instrument: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record one exposure measurement against a show.

    The limit defaults to the house limit for the zone kind, else
    the cue's target zone, else the audience limit; a recorded
    limit may be stricter (an instrument or licence figure) but
    readiness still judges the value against the house limit. An
    exclusion-zone measurement stores the audience limit for the
    record and passes only at zero. A failing measurement on an
    approved show drops it to ``risk_assessed`` immediately.
    """
    actor = require_actor(actor)
    measurement_code = clean_code(code, "measurement code")
    measured = parse_date(measured_on, "measured_on")
    bounded_int(irradiance_uw_cm2_value, "irradiance_uw_cm2", minimum=0, maximum=100_000_000)
    if limit_uw_cm2 is not None:
        bounded_int(limit_uw_cm2, "limit_uw_cm2", minimum=1, maximum=100_000_000)
    show = _show_record(conn, show_code)
    _refuse_retired_show(show, "measurements")
    cue: dict[str, Any] | None = None
    if cue_sequence is not None:
        bounded_int(cue_sequence, "cue_sequence", minimum=1, maximum=10_000)
        row = conn.execute(
            "SELECT id FROM laser_cues WHERE show_id = ? AND sequence = ?",
            (show["id"], cue_sequence),
        ).fetchone()
        if row is None:
            raise NotFoundError(
                f"laser show {show['code']} has no cue sequence {cue_sequence}",
                code="laser_cue_not_found",
            )
        cue = _cue_record(conn, int(row["id"]))
    zone: dict[str, Any] | None = None
    if zone_code is not None:
        zone = _zone_record(conn, zone_code)
        if int(zone["show_id"]) != int(show["id"]):
            raise ValidationError(
                f"zone {zone['code']} belongs to show {zone['show_code']}," f" not {show['code']}",
                code="zone_show_mismatch",
            )
    if limit_uw_cm2 is None:
        if zone is not None and ZONE_LIMITS_UW_CM2[str(zone["kind"])] is not None:
            limit = int(ZONE_LIMITS_UW_CM2[str(zone["kind"])] or LIMIT_AUDIENCE_UW_CM2)
        elif cue is not None:
            limit = int(cue["house_limit_uw_cm2"])
        else:
            limit = LIMIT_AUDIENCE_UW_CM2
    else:
        limit = limit_uw_cm2
    with mutate(conn):
        _unique_code(conn, "laser_measurements", measurement_code, "laser measurement")
        cursor = conn.execute(
            "INSERT INTO laser_measurements (code, show_id, cue_id, zone_id,"
            " measured_on, measured_by, irradiance_uw_cm2, limit_uw_cm2,"
            " instrument, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                measurement_code,
                show["id"],
                int(cue["id"]) if cue is not None else None,
                int(zone["id"]) if zone is not None else None,
                measured.isoformat(),
                clean_text(measured_by, "measured_by"),
                irradiance_uw_cm2_value,
                limit,
                clean_text(instrument, "instrument", max_length=120, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "lasers.measurement_add",
            "laser_measurement",
            int(cursor.lastrowid or 0),
            {
                "code": measurement_code,
                "show": show["code"],
                "cue_sequence": cue_sequence,
                "zone": zone["code"] if zone is not None else None,
                "irradiance_uw_cm2": irradiance_uw_cm2_value,
                "limit_uw_cm2": limit,
            },
        )
        made = _measurement_record(conn, measurement_code)
        dropped = False
        if not made["passed"]:
            dropped = _drop_approved_show(
                conn, actor, show, f"failing measurement {measurement_code}"
            )
    result = _measurement_record(conn, measurement_code)
    result["show_status"] = _show_record(conn, str(show["code"]))["status"]
    result["dropped_approval"] = dropped
    return result


def list_measurements(
    conn: sqlite3.Connection,
    *,
    show_code: str | None = None,
    cue_sequence: int | None = None,
    zone_code: str | None = None,
) -> list[dict[str, Any]]:
    """Measurements by show, date and code, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if show_code is not None:
        clauses.append("m.show_id = ?")
        params.append(_show_record(conn, show_code)["id"])
    if cue_sequence is not None:
        clauses.append("c.sequence = ?")
        params.append(cue_sequence)
    if zone_code is not None:
        clauses.append("m.zone_id = ?")
        params.append(_zone_record(conn, zone_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.*, s.code AS show_code, c.sequence AS cue_sequence,"
        " z.code AS zone_code, z.kind AS zone_kind FROM laser_measurements m"
        " JOIN laser_shows s ON s.id = m.show_id"
        " LEFT JOIN laser_cues c ON c.id = m.cue_id"
        f" LEFT JOIN laser_zones z ON z.id = m.zone_id {where}"
        " ORDER BY s.code, m.measured_on, m.id",
        params,
    ).fetchall()
    return [_measurement_view(dict(row)) for row in rows]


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
    """Record one pre-show check; a fail drops an approved show.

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
        _unique_code(conn, "laser_checks", check_code, "laser check")
        cursor = conn.execute(
            "INSERT INTO laser_checks (code, show_id, performance_id, kind,"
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
            "lasers.check_add",
            "laser_check",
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
        " pr.code AS production_code FROM laser_checks k"
        " JOIN laser_shows s ON s.id = k.show_id"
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
        "INSERT INTO laser_incidents (code, show_id, unit_id, reported_by,"
        " severity, description, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (code, show_id, unit_id, reported_by, severity, description, notes),
    )
    incident_id = int(cursor.lastrowid or 0)
    audit.record(
        conn,
        actor,
        "lasers.incident_add",
        "laser_incident",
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
            "SELECT DISTINCT s.code FROM laser_shows s"
            " JOIN laser_cues c ON c.show_id = s.id"
            " WHERE c.unit_id = ? AND s.status = 'approved' ORDER BY s.code",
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
    and any approved show whose cues use its unit.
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
        _unique_code(conn, "laser_incidents", incident_code, "laser incident")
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
        " FROM laser_incidents i"
        " LEFT JOIN laser_shows s ON s.id = i.show_id"
        f" LEFT JOIN laser_units u ON u.id = i.unit_id {where}"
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
            f"laser incident {incident['code']} is already under review", code="no_change"
        )
    if incident["status"] == "resolved":
        raise StateError(
            f"laser incident {incident['code']} is resolved", code="laser_incident_resolved"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE laser_incidents SET status = 'under_review' WHERE id = ?", (incident["id"],)
        )
        audit.record(
            conn,
            actor,
            "lasers.incident_review",
            "laser_incident",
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
        raise StateError(f"laser incident {incident['code']} is already resolved", code="no_change")
    if resolver.casefold() == str(incident["reported_by"]).casefold():
        raise StateError(
            f"resolver {resolver} reported {incident['code']};" " resolution needs a second person",
            code="resolver_is_reporter",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE laser_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), resolver, incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "lasers.incident_resolve",
            "laser_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolved_by": resolver},
        )
    return _incident_record(conn, code)


def _open_incidents_for_show(
    conn: sqlite3.Connection, show: dict[str, Any]
) -> list[dict[str, Any]]:
    """Open incidents on the show or on units its cues use."""
    rows = conn.execute(
        "SELECT DISTINCT i.code, i.severity, i.status FROM laser_incidents i"
        " LEFT JOIN laser_cues c ON c.unit_id = i.unit_id AND c.show_id = ?"
        " WHERE i.status IN ('open', 'under_review')"
        " AND (i.show_id = ? OR c.id IS NOT NULL) ORDER BY i.code",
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
            f"laser unit {unit['code']} is retired; no new maintenance",
            code="laser_unit_retired",
        )
    with mutate(conn):
        _unique_code(conn, "laser_maintenance", maintenance_code, "laser maintenance")
        cursor = conn.execute(
            "INSERT INTO laser_maintenance (code, unit_id, kind, scheduled_on,"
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
            "lasers.maintenance_add",
            "laser_maintenance",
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
        " FROM laser_maintenance m JOIN laser_units u ON u.id = m.unit_id"
        f" {where} ORDER BY u.code, m.scheduled_on, m.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def _release_unit_if_idle(conn: sqlite3.Connection, unit_id: int) -> bool:
    """Return a maintenance unit to active when no job is running.

    Call inside mutate, after the finishing job has left
    ``in_progress``. A retired unit is never revived.
    """
    unit = conn.execute("SELECT status FROM laser_units WHERE id = ?", (unit_id,)).fetchone()
    if unit is None or unit["status"] != "maintenance":
        return False
    running = conn.execute(
        "SELECT id FROM laser_maintenance WHERE unit_id = ? AND status = 'in_progress'",
        (unit_id,),
    ).fetchone()
    if running is not None:
        return False
    conn.execute("UPDATE laser_units SET status = 'active' WHERE id = ?", (unit_id,))
    return True


def start_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Start scheduled maintenance.

    Starting a repair or alignment takes an active unit into
    ``maintenance``: it leaves the cue pool and the hire pool until
    the work finishes. Cleaning, inspection and calibration are
    bench work that does not change the unit's status.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"laser maintenance {job['code']} is {job['status']};" " only scheduled work can start",
            code="laser_maintenance_not_scheduled",
        )
    if job["unit_status"] == "retired":
        raise StateError(f"laser unit {job['unit_code']} is retired", code="laser_unit_retired")
    with mutate(conn):
        conn.execute(
            "UPDATE laser_maintenance SET status = 'in_progress' WHERE id = ?", (job["id"],)
        )
        unit_down = False
        if job["kind"] in UNIT_DOWN_KINDS and job["unit_status"] == "active":
            conn.execute(
                "UPDATE laser_units SET status = 'maintenance' WHERE id = ?", (job["unit_id"],)
            )
            unit_down = True
        audit.record(
            conn,
            actor,
            "lasers.maintenance_start",
            "laser_maintenance",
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
    returns to ``active``; a completed scan-fail calibration
    restarts its 180-day clock.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"laser maintenance {job['code']} is {job['status']};"
            " only in-progress work can complete",
            code="laser_maintenance_not_in_progress",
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
            "UPDATE laser_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), final_cost, job["id"]),
        )
        released = _release_unit_if_idle(conn, int(job["unit_id"]))
        audit.record(
            conn,
            actor,
            "lasers.maintenance_complete",
            "laser_maintenance",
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
            f"laser maintenance {job['code']} is {job['status']} and cannot be cancelled",
            code="laser_maintenance_not_cancellable",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_maintenance SET status = 'cancelled' WHERE id = ?", (job["id"],))
        released = _release_unit_if_idle(conn, int(job["unit_id"]))
        audit.record(
            conn,
            actor,
            "lasers.maintenance_cancel",
            "laser_maintenance",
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
    is an overlap, because the unit cannot be in two places.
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
            f"laser unit {unit['code']} is {unit['status']}; hires need an active unit",
            code="laser_unit_not_active",
        )
    with mutate(conn):
        _unique_code(conn, "laser_hires", hire_code, "laser hire")
        clash = conn.execute(
            "SELECT code, starts_on, ends_on FROM laser_hires"
            " WHERE unit_id = ? AND status IN ('booked', 'out')"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on, code",
            (unit["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"laser unit {unit['code']} is already hired {clash['starts_on']}"
                f" to {clash['ends_on']} ({clash['code']})",
                code="laser_hire_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO laser_hires (code, unit_id, hirer, starts_on, ends_on,"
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
            "lasers.hire_add",
            "laser_hire",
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
        " FROM laser_hires h JOIN laser_units u ON u.id = h.unit_id"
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
            f"laser hire {hire['code']} is {hire['status']}; only a booked hire can go out",
            code="laser_hire_not_booked",
        )
    if hire["unit_status"] != "active":
        raise StateError(
            f"laser unit {hire['unit_code']} is {hire['unit_status']}; it cannot go out",
            code="laser_unit_not_active",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_hires SET status = 'out' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "lasers.hire_out",
            "laser_hire",
            int(hire["id"]),
            {"code": hire["code"], "unit": hire["unit_code"]},
        )
    return _hire_record(conn, code)


def _auto_incident_code(conn: sqlite3.Connection, hire_code: str) -> str:
    base = f"INC-{hire_code}"[:32].rstrip("-_")
    candidate = base
    suffix = 2
    while conn.execute("SELECT id FROM laser_incidents WHERE code = ?", (candidate,)).fetchone():
        tail = f"-{suffix}"
        candidate = base[: 32 - len(tail)] + tail
        suffix += 1
    return candidate


def hire_return(
    conn: sqlite3.Connection, actor: str, code: str, *, condition_in: str
) -> dict[str, Any]:
    """Take a unit back from hire, recording its condition.

    A damaged return auto-files a medium incident in the actor's
    name and sends the unit to maintenance: it does not go back
    into the cue or hire pool until somebody has looked at it.
    """
    actor = require_actor(actor)
    choice(condition_in, HIRE_CONDITIONS, "condition_in")
    hire = _hire_record(conn, code)
    if hire["status"] != "out":
        raise StateError(
            f"laser hire {hire['code']} is {hire['status']}; only an out hire can return",
            code="laser_hire_not_out",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE laser_hires SET status = 'returned', condition_in = ? WHERE id = ?",
            (condition_in, hire["id"]),
        )
        incident_code: str | None = None
        if condition_in == "damaged":
            incident_code = _auto_incident_code(conn, str(hire["code"]))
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
            if hire["unit_status"] == "active":
                conn.execute(
                    "UPDATE laser_units SET status = 'maintenance' WHERE id = ?",
                    (hire["unit_id"],),
                )
        audit.record(
            conn,
            actor,
            "lasers.hire_return",
            "laser_hire",
            int(hire["id"]),
            {
                "code": hire["code"],
                "unit": hire["unit_code"],
                "condition_in": condition_in,
                "incident": incident_code,
            },
        )
    made = _hire_record(conn, code)
    made["incident_code"] = incident_code
    return made


def hire_cancel(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a booked hire; a unit already out must come back."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"laser hire {hire['code']} is {hire['status']}; only a booked hire can cancel",
            code="laser_hire_not_booked",
        )
    with mutate(conn):
        conn.execute("UPDATE laser_hires SET status = 'cancelled' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "lasers.hire_cancel",
            "laser_hire",
            int(hire["id"]),
            {"code": hire["code"], "unit": hire["unit_code"]},
        )
    return _hire_record(conn, code)


# ------------------------------------------------------------------ reports


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one show on ``as_of``: blockers and warnings.

    Blockers: the show retired or still in draft, no current LSO,
    no cues or zones, cue sequences not contiguous from 1, a cue
    unit not active or out on hire that day, audience targeting
    without the scanning flag, a static audience beam, computed
    audience irradiance over the house limit at the nearest
    audience zone (or no audience zone to compute against), a cue
    whose latest measurement is missing, failing, or over the house
    limit for its target, a failing exclusion-zone measurement,
    open incidents on the show or its units, and overdue scan-fail
    calibration on a unit in use. Warnings never block: a cue over
    80% of its unit's maximum, a latest measurement within 10% of
    its limit, and LSO certification or calibration running out
    inside 30 days. Approval enforces exactly this gate.
    """
    day = parse_date(as_of, "as_of")
    show = _show_record(conn, code)
    cues = list_cues(conn, show_code=str(show["code"]))
    zones = list_zones(conn, show_code=str(show["code"]))
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if show["status"] == "retired":
        blockers.append({"code": "show_retired", "message": "show is retired"})
    elif show["status"] == "draft":
        blockers.append({"code": "show_not_assessed", "message": "show has not been risk assessed"})
    blockers.extend(_lso_blockers(conn, show, day))
    if show["lso_person_id"] is not None:
        record = _lso_record(conn, int(show["lso_person_id"]))
        if record is not None and _certification_state(record, day) == "current":
            expires = parse_date(str(record["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": "lso_certification_expiring",
                        "message": (
                            f"LSO certification expires {record['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
    if not cues:
        blockers.append({"code": "no_cues", "message": "no cues"})
    if not zones:
        blockers.append({"code": "no_zones", "message": "no zones"})
    sequences = [int(cue["sequence"]) for cue in cues]
    if sequences and sequences != list(range(1, len(sequences) + 1)):
        blockers.append(
            {
                "code": "cue_sequence_gap",
                "message": f"cue sequences {sequences} are not contiguous from 1",
            }
        )
    audience_zones = [zone for zone in zones if zone["kind"] == "audience"]
    nearest_audience = (
        min(int(zone["min_distance_m_x10"]) for zone in audience_zones) if audience_zones else None
    )
    cue_reports: list[dict[str, Any]] = []
    units_seen: dict[int, dict[str, Any]] = {}
    for cue in cues:
        units_seen[int(cue["unit_id"])] = cue
        label = f"cue {cue['sequence']} ({cue['unit_code']})"
        if cue["unit_status"] != "active":
            blockers.append(
                {
                    "code": "cue_unit_not_active",
                    "message": f"{label}: unit is {cue['unit_status']}",
                }
            )
        if int(cue["power_mw"]) > int(cue["unit_max_power_mw"]):
            blockers.append(
                {
                    "code": "cue_power_over_max",
                    "message": (
                        f"{label}: {cue['power_mw']} mW over unit maximum"
                        f" {cue['unit_max_power_mw']} mW"
                    ),
                }
            )
        elif int(cue["power_mw"]) * 5 > int(cue["unit_max_power_mw"]) * 4:
            warnings.append(
                {
                    "code": "cue_near_unit_max",
                    "message": (
                        f"{label}: {cue['power_mw']} mW is over 80% of unit"
                        f" maximum {cue['unit_max_power_mw']} mW"
                    ),
                }
            )
        if cue["target_zone"] == "audience" and not show["audience_scanning"]:
            blockers.append(
                {
                    "code": "audience_scanning_off",
                    "message": f"{label}: targets the audience with scanning off",
                }
            )
        if cue["target_zone"] == "audience" and cue["static_beam"]:
            blockers.append(
                {
                    "code": "static_audience_beam",
                    "message": f"{label}: static beam into the audience",
                }
            )
        computed: int | None = None
        if nearest_audience is not None:
            computed = irradiance_uw_cm2(int(cue["power_mw"]), nearest_audience)
            if cue["target_zone"] in ("audience", "above_audience") and (
                computed > LIMIT_AUDIENCE_UW_CM2
            ):
                blockers.append(
                    {
                        "code": "computed_over_audience_limit",
                        "message": (
                            f"{label}: computed {computed} uW/cm2 at the"
                            f" nearest audience zone over the"
                            f" {LIMIT_AUDIENCE_UW_CM2} uW/cm2 limit"
                        ),
                    }
                )
        elif cue["target_zone"] in ("audience", "above_audience"):
            blockers.append(
                {
                    "code": "no_audience_zone",
                    "message": f"{label}: no audience zone to judge exposure against",
                }
            )
        latest = _latest_measurement_for_cue(conn, int(cue["id"]))
        if latest is None:
            blockers.append(
                {
                    "code": "cue_unmeasured",
                    "message": f"{label}: no measurement on record",
                }
            )
        elif not latest["passed"]:
            blockers.append(
                {
                    "code": "cue_measurement_failing",
                    "message": (
                        f"{label}: latest measurement {latest['code']}"
                        f" {latest['irradiance_uw_cm2']} uW/cm2 over limit"
                        f" {latest['limit_uw_cm2']} uW/cm2"
                    ),
                }
            )
        elif int(latest["irradiance_uw_cm2"]) > int(cue["house_limit_uw_cm2"]):
            blockers.append(
                {
                    "code": "cue_measurement_over_house_limit",
                    "message": (
                        f"{label}: latest measurement {latest['code']}"
                        f" {latest['irradiance_uw_cm2']} uW/cm2 over the house"
                        f" limit {cue['house_limit_uw_cm2']} uW/cm2"
                    ),
                }
            )
        elif int(latest["irradiance_uw_cm2"]) * 10 >= int(latest["limit_uw_cm2"]) * 9:
            warnings.append(
                {
                    "code": "measurement_near_limit",
                    "message": (
                        f"{label}: measurement {latest['code']}"
                        f" {latest['irradiance_uw_cm2']} uW/cm2 within 10% of"
                        f" limit {latest['limit_uw_cm2']} uW/cm2"
                    ),
                }
            )
        cue_reports.append(
            {
                "sequence": cue["sequence"],
                "unit_code": cue["unit_code"],
                "effect": cue["effect"],
                "power_mw": cue["power_mw"],
                "target_zone": cue["target_zone"],
                "static_beam": cue["static_beam"],
                "house_limit_uw_cm2": cue["house_limit_uw_cm2"],
                "computed_audience_uw_cm2": computed,
                "nearest_audience_m_x10": nearest_audience,
                "latest_measurement_code": latest["code"] if latest is not None else None,
                "latest_measurement_uw_cm2": (
                    latest["irradiance_uw_cm2"] if latest is not None else None
                ),
                "latest_measurement_passed": latest["passed"] if latest is not None else None,
            }
        )
    for zone in zones:
        if zone["kind"] != "exclusion":
            continue
        row = conn.execute(
            "SELECT code, irradiance_uw_cm2 FROM laser_measurements"
            " WHERE zone_id = ? ORDER BY measured_on DESC, id DESC LIMIT 1",
            (zone["id"],),
        ).fetchone()
        if row is not None and int(row["irradiance_uw_cm2"]) > 0:
            blockers.append(
                {
                    "code": "exclusion_zone_measured",
                    "message": (
                        f"exclusion zone {zone['code']}: latest measurement"
                        f" {row['code']} found {row['irradiance_uw_cm2']} uW/cm2;"
                        " the beam must never enter"
                    ),
                }
            )
    incidents = _open_incidents_for_show(conn, show)
    if incidents:
        named = ", ".join(
            f"{row['code']} ({row['severity']}, {row['status']})" for row in incidents
        )
        blockers.append({"code": "open_incidents", "message": f"open incident(s): {named}"})
    unit_reports: list[dict[str, Any]] = []
    for unit_id, cue in sorted(units_seen.items(), key=lambda item: str(item[1]["unit_code"])):
        unit = _unit_record(conn, str(cue["unit_code"]))
        due = calibration_due_on(conn, unit_id)
        if due is None:
            blockers.append(
                {
                    "code": "calibration_never_done",
                    "message": f"unit {unit['code']}: scan-fail calibration never done",
                }
            )
        elif day > due:
            blockers.append(
                {
                    "code": "calibration_overdue",
                    "message": (
                        f"unit {unit['code']}: scan-fail calibration ran out"
                        f" {due.isoformat()} ({(day - due).days} day(s) before"
                        f" {day.isoformat()})"
                    ),
                }
            )
        elif (due - day).days <= WARNING_WINDOW_DAYS:
            warnings.append(
                {
                    "code": "calibration_due_soon",
                    "message": (
                        f"unit {unit['code']}: scan-fail calibration due"
                        f" {due.isoformat()} ({(due - day).days} day(s) after"
                        f" {day.isoformat()})"
                    ),
                }
            )
        hire = conn.execute(
            "SELECT code FROM laser_hires WHERE unit_id = ? AND status = 'out'"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY code",
            (unit_id, day.isoformat(), day.isoformat()),
        ).fetchone()
        if hire is not None:
            blockers.append(
                {
                    "code": "cue_unit_on_hire",
                    "message": f"unit {unit['code']} is out on hire {hire['code']}",
                }
            )
        unit_reports.append(
            {
                "unit_code": unit["code"],
                "unit_status": unit["status"],
                "max_power_mw": unit["max_power_mw"],
                "nohd_m_x10": nohd_m_x10(int(unit["max_power_mw"])),
                "calibration_due_on": due.isoformat() if due is not None else None,
            }
        )
    return {
        "show_code": show["code"],
        "title": show["title"],
        "production_code": show["production_code"],
        "status": show["status"],
        "as_of": day.isoformat(),
        "lso_code": show["lso_code"],
        "audience_scanning": show["audience_scanning"],
        "cues": cue_reports,
        "units": unit_reports,
        "blockers": blockers,
        "warnings": warnings,
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "ready": not blockers,
    }


def performance_readiness(
    conn: sqlite3.Connection, code: str, performance_id: int
) -> dict[str, Any]:
    """Whether one show may run at one performance.

    The show must be approved and still pass the readiness gate on
    the performance date, and the latest check of every one of the
    five kinds for that performance must be a pass. A missing kind
    blocks exactly like a failing one: unchecked is not checked.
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
            {
                "code": "show_not_approved",
                "message": f"show is {show['status']}, not approved",
            }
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
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }


def calibration_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = WARNING_WINDOW_DAYS,
) -> dict[str, Any]:
    """Scan-fail calibration state across the live fleet.

    Retired units are excluded. A unit never calibrated is overdue
    with ``days_overdue`` null (there is no due date to count
    from); otherwise overdue counts whole days past the due date,
    and due-soon covers the next ``within_days`` inclusive.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM laser_units WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        unit = _unit_record(conn, str(row["code"]))
        last = _last_calibration_on(conn, int(unit["id"]))
        due = calibration_due_on(conn, int(unit["id"]))
        entry: dict[str, Any] = {
            "unit_code": unit["code"],
            "status": unit["status"],
            "last_calibration_on": last.isoformat() if last is not None else None,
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


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, shows, incidents, diary risks.

    Fleet value counts the live (non-retired) fleet at purchase
    cost. Maintenance spend is completed work only. Expiring
    certifications are current records running out inside 30 days;
    already-expired ones are counted separately. Shows not ready
    are live shows whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    overdue calibrations, overdue hire returns, and approved shows
    that no longer pass their gate.
    """
    day = parse_date(as_of, "as_of")
    unit_counts = {status: 0 for status in UNIT_STATUSES}
    fleet_value = 0
    maintenance_value = 0
    for row in conn.execute("SELECT status, purchase_cost_cents FROM laser_units").fetchall():
        unit_counts[str(row["status"])] += 1
        if row["status"] != "retired":
            fleet_value += int(row["purchase_cost_cents"])
        if row["status"] == "maintenance":
            maintenance_value += int(row["purchase_cost_cents"])
    show_counts = {status: 0 for status in SHOW_STATUSES}
    for row in conn.execute("SELECT status FROM laser_shows").fetchall():
        show_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM laser_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM laser_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    open_by_severity = {severity: 0 for severity in INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM laser_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    expiring: list[dict[str, Any]] = []
    expired_count = 0
    for operator in list_operators(conn):
        state = _certification_state(operator, day)
        if state == "expired":
            expired_count += 1
        elif state == "current":
            expires = parse_date(str(operator["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                expiring.append(
                    {
                        "code": operator["code"],
                        "person_code": operator["person_code"],
                        "role": operator["role"],
                        "expires_on": operator["expires_on"],
                        "days_until_expiry": (expires - day).days,
                    }
                )
    calibrations = calibration_report(conn, as_of=day.isoformat())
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
        + calibrations["overdue_count"]
        + len(overdue_hires)
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "unit_counts": unit_counts,
        "fleet_count": sum(unit_counts.values()) - unit_counts["retired"],
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "show_counts": show_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "overdue_calibrations": calibrations["overdue"],
        "overdue_calibration_count": calibrations["overdue_count"],
        "due_soon_calibration_count": calibrations["due_soon_count"],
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
