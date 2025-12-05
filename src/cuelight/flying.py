"""Performer flying and wire work: systems, hardware, plots and gates.

Flying a performer is a load path with a person on the end of it:
a track, winch or drum, the wire, shackles, swivels and pulleys,
and a harness fitted to one named body of a recorded weight. A
cue that runs is that whole chain rated for the load the cue
actually makes, a certified operator and rigger, a performer who
has been signed off at ground, low and full height in that order,
and an approval signed by somebody who is not the operator. This
module enforces that chain, and keeps the money exact in integer
cents.

House dynamic-load model (simplified, stated as such)
-----------------------------------------------------
Masses and ratings are stored in tenths of a kilogram
(``*_kg_x10``), speeds in hundredths of a metre per second,
distances and heights in tenths of a metre, and ramp times in
tenths of a second, so every figure stays integer-exact.

A cue accelerates its performer from rest to its stated peak
speed over its stated ramp time, so the peak acceleration is
``a = peak_speed / ramp_time`` and the line tension while
accelerating (or decelerating at the same rate) is the static
weight scaled by ``1 + a / g`` with ``g = 9.81 m/s^2``. The
**dynamic load** is therefore::

    dynamic_kg = flying_mass_kg * (1 + peak_speed / (ramp_time * 9.81))

where the flying mass is the performer's recorded weight plus
the costume and props allowance. For example an 80.0 kg flying
mass reaching 2.00 m/s over a 1.0 s ramp loads the line at
80.0 * (1 + 2.00 / 9.81) = 96.3 kg.

Every rating in the load path -- the system, the harness, and
each piece of hardware rigged into the cue -- is a minimum
breaking strength. The plot states a safety factor (5.0 unless
stated otherwise); the gate is::

    dynamic_load * safety_factor <= weakest rating in the load path

so the same cue at safety factor 5.0 needs every component
rated at 481.5 kg or better, and the allowable dynamic load of
a 600.0 kg weakest link is 120.0 kg. Utilisation is the required
rating as basis points of the weakest rating.

A cue must also be kinematically honest: its average speed
(travel over duration) may not exceed its stated peak speed, its
peak speed may not exceed the system's maximum, its travel may
not exceed the track length of a track system, and its height
may not exceed the plot's stated ceiling. Two cues for one
performer, or on one system, may not overlap in the cue
timeline, and cue start offsets do not go backwards as the
sequence advances.

Hardware life (house figures, stated as such): a harness or
other component retires at whichever comes first of its stated
maximum age from manufacture and its stated maximum flight
cycles; at or past either limit it counts for nothing, and past
80% of either it warns. Its inspection must be unexpired. A
performer fit check is current for 90 days. Recorded flights
add cycles to every harness and component in the load paths
flown, and a flight that would push a component past its cycle
limit is refused before it is recorded.

Rules are enforced, not merely recorded:

* **systems** (track, manual winch, motorised winch, drum) state
  a track length, a drum diameter, a rated capacity and a
  maximum speed, and walk ``active -> maintenance -> active``
  under maintenance and hire damage, with ``quarantined`` after
  an incident and ``retired`` terminal. A non-active system
  takes no cues and no hires;
* **hardware** (harness, carrier, shackle, swivel, wire rope,
  pulley, connector) carries a unique serial, a rated load, a
  manufacture date, an age and cycle life, and an inspection
  expiry. An incident against it quarantines it at once; it
  returns only through a release that requires every incident
  resolved and the inspection current. Retirement by age or
  cycles is computed, never merely asserted;
* **operators and riggers** are active people certified for a
  stated window (expiry strictly after certification).
  Suspension is immediate; an expired or suspended certification
  counts for nothing at assessment, approval or readiness. A
  plot names one certified operator and one certified rigger,
  and they must be different people;
* a **plot** belongs to a production, states its safety factor
  and height ceiling, and walks ``draft -> risk_assessed ->
  approved``, with ``retired`` from any live state. Risk
  assessment requires the certified operator and rigger, at
  least one performer and at least one cue. Approval requires
  the readiness gate below with no blockers, and the approver
  must not be the named operator (separation of duties, compared
  by name). An approved plot is frozen: no new performers, cues,
  load-path hardware or operator swaps. A failing check or any
  incident touching the plot, its systems or its hardware drops
  it back to ``risk_assessed`` at once -- approval never survives
  contrary evidence;
* **performers** are cast into a plot with a recorded weight, a
  costume allowance, one harness and a fit check. One harness
  flies one performer per plot; a failed or stale fit check
  blocks the gate;
* **cues** fly one performer of the plot on one system, with
  unique sequence numbers that must be contiguous from 1 before
  approval. Load-path hardware is rigged into a cue as primary
  or backup; the weakest rating among system, harness and
  rigged hardware governs the safety-factor gate;
* **sign-offs** record the rehearsal progression per performer:
  ``ground`` then ``low`` (at or under 2.0 m) then ``full``
  (above 2.0 m), each stage requiring a current pass at the
  previous one, signed by a person holding a current operator
  or rigger certification. The latest sign-off at each stage
  governs, and a later failure revokes the progression. The
  gate requires a full-height pass for every performer who
  flies a cue;
* **checks** are the six pre-show kinds -- harness check, track
  clear, winch test, e-stop, comms and rescue plan. Performance
  readiness requires the latest check of every kind for that
  performance to pass;
* **flights** are recorded per performance against an approved
  plot: every cue is flown the stated number of times, cycles
  accumulate on the harnesses and hardware in the load paths,
  and the operator fee is exact cents;
* **incidents** walk ``open -> under_review -> resolved``
  against a plot, a system or a piece of hardware. Any incident
  drops every approved plot it touches and quarantines named
  hardware; open incidents block approval; resolution needs a
  resolver who is not the reporter;
* **maintenance** walks ``scheduled -> in_progress -> done``
  with a cancelled branch, against one system or component.
  Starting repair-class work takes an active asset into
  ``maintenance``; finishing (or cancelling) the last
  in-progress job returns it to ``active`` -- unless it is
  quarantined, which maintenance alone never clears. A completed
  inspection may state the next inspection date, which becomes
  the asset's expiry. Completed costs accumulate per asset and
  per kind in exact cents; estimates never count as spend;
* **hires** book a system or component out and back.
  Overlapping live hires of one asset are refused, as are hires
  of non-active assets. Returning an asset damaged auto-files a
  medium incident in the actor's name and quarantines hardware
  (a damaged system goes to maintenance). Fees and deposits
  total in exact cents; assets out past their return date
  surface in the digest.

Reports cover per-plot readiness (blockers and warnings: load
utilisation over 80% of the weakest rating, speed over 80% of a
system maximum, harness life or fit checks running out,
certification or inspections expiring), per-performance
readiness, the cue load table, inspection due/overdue, harness
life, flight totals per plot and production, and a digest of
fleet value, maintenance and flight spend, open incidents,
expiring certifications and inspections and hires.
"""

from __future__ import annotations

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

ASSET_KINDS = ("system", "hardware")
SYSTEM_KINDS = ("track", "manual_winch", "motorised_winch", "drum")
SYSTEM_STATUSES = ("active", "maintenance", "quarantined", "retired")
HARDWARE_KINDS = (
    "harness",
    "carrier",
    "shackle",
    "swivel",
    "wire_rope",
    "pulley",
    "connector",
)
HARDWARE_STATUSES = ("active", "maintenance", "quarantined", "retired")
OPERATOR_ROLES = ("operator", "rigger")
OPERATOR_STATUSES = ("active", "suspended", "expired")
PLOT_STATUSES = ("draft", "risk_assessed", "approved", "retired")
LIVE_PLOT_STATUSES = ("draft", "risk_assessed", "approved")
PERFORMER_STATUSES = ("active", "withdrawn")
LOAD_PATH_ROLES = ("primary", "backup")
SIGNOFF_STAGES = ("ground", "low", "full")
SIGNOFF_RESULTS = ("pass", "fail")
CHECK_KINDS = (
    "harness_check",
    "track_clear",
    "winch_test",
    "e_stop",
    "comms",
    "rescue_plan",
)
CHECK_RESULTS = ("pass", "fail")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
MAINTENANCE_KINDS = (
    "inspection",
    "repair",
    "wire_replacement",
    "harness_service",
    "winch_service",
    "track_service",
)
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
ASSET_DOWN_KINDS = (
    "repair",
    "wire_replacement",
    "harness_service",
    "winch_service",
    "track_service",
)
HIRE_STATUSES = ("booked", "out", "returned", "cancelled")
LIVE_HIRE_STATUSES = ("booked", "out")
HIRE_CONDITIONS = ("good", "worn", "damaged")

GRAVITY_CM_S2 = 981
DEFAULT_SAFETY_FACTOR_X10 = 50
FIT_CHECK_VALID_DAYS = 90
FIT_WARNING_DAYS = 14
LOW_SIGNOFF_MAX_HEIGHT_M_X10 = 20
WARNING_WINDOW_DAYS = 30
INSPECTION_WARNING_DAYS = 30
LIFE_WARNING_BP = 8000
MAX_VALUE_CENTS = 100_000_000

_ASSET_TABLES = {"system": "flying_systems", "hardware": "flying_hardware"}
_ASSET_COLUMNS = {"system": "system_id", "hardware": "hardware_id"}


# ------------------------------------------------------------------- model


def _round_half_up(numerator: int, denominator: int) -> int:
    """Integer division rounding half up, sign-aware."""
    if numerator >= 0:
        return (numerator + denominator // 2) // denominator
    return -((-numerator + denominator // 2) // denominator)


def dynamic_factor_bp(peak_speed_m_s_x100: int, ramp_seconds_x10: int) -> int:
    """Dynamic factor ``1 + a/g`` in basis points, rounded half up.

    ``a = peak_speed / ramp_time``; 2.00 m/s over 1.0 s is
    1 + 2.00/9.81 = 1.2039, i.e. 12039 bp.
    """
    bounded_int(peak_speed_m_s_x100, "peak_speed_m_s_x100", minimum=0, maximum=100_000)
    bounded_int(ramp_seconds_x10, "ramp_seconds_x10", minimum=1, maximum=100_000)
    extra = _round_half_up(peak_speed_m_s_x100 * 10 * 10_000, ramp_seconds_x10 * GRAVITY_CM_S2)
    return 10_000 + extra


def dynamic_load_kg_x10(
    flying_mass_kg_x10: int, peak_speed_m_s_x100: int, ramp_seconds_x10: int
) -> int:
    """Peak line load in tenths of a kg under the house model.

    Static flying mass scaled by ``1 + peak_speed/(ramp*g)``;
    80.0 kg at 2.00 m/s over 1.0 s loads the line at 96.3 kg.
    """
    bounded_int(flying_mass_kg_x10, "flying_mass_kg_x10", minimum=0, maximum=100_000_000)
    bounded_int(peak_speed_m_s_x100, "peak_speed_m_s_x100", minimum=0, maximum=100_000)
    bounded_int(ramp_seconds_x10, "ramp_seconds_x10", minimum=1, maximum=100_000)
    denominator = ramp_seconds_x10 * GRAVITY_CM_S2
    return _round_half_up(
        flying_mass_kg_x10 * (denominator + peak_speed_m_s_x100 * 10), denominator
    )


def required_rating_kg_x10(dynamic_load_x10: int, safety_factor_x10: int) -> int:
    """Rating the weakest link must carry: dynamic load x factor."""
    bounded_int(dynamic_load_x10, "dynamic_load_kg_x10", minimum=0, maximum=100_000_000)
    bounded_int(safety_factor_x10, "safety_factor_x10", minimum=1, maximum=1000)
    return _round_half_up(dynamic_load_x10 * safety_factor_x10, 10)


def allowable_load_kg_x10(weakest_rating_x10: int, safety_factor_x10: int) -> int:
    """Dynamic load a weakest rating may carry at the factor."""
    bounded_int(weakest_rating_x10, "weakest_rating_kg_x10", minimum=0, maximum=100_000_000)
    bounded_int(safety_factor_x10, "safety_factor_x10", minimum=1, maximum=1000)
    return weakest_rating_x10 * 10 // safety_factor_x10


def utilisation_bp(required_rating_x10: int, weakest_rating_x10: int) -> int:
    """Required rating as basis points of the weakest rating."""
    bounded_int(required_rating_x10, "required_rating_kg_x10", minimum=0, maximum=100_000_000)
    bounded_int(weakest_rating_x10, "weakest_rating_kg_x10", minimum=1, maximum=100_000_000)
    return _round_half_up(required_rating_x10 * 10_000, weakest_rating_x10)


def average_speed_m_s_x100(travel_m_x10: int, duration_seconds: int) -> int:
    """Mean speed of a cue in hundredths of a metre per second."""
    bounded_int(travel_m_x10, "travel_m_x10", minimum=0, maximum=1_000_000)
    bounded_int(duration_seconds, "duration_seconds", minimum=1, maximum=86_400)
    return _round_half_up(travel_m_x10 * 10, duration_seconds)


def retirement_date(manufactured_on: date, max_age_years: int) -> date:
    """The date a component ages out: manufacture plus its life."""
    bounded_int(max_age_years, "max_age_years", minimum=1, maximum=100)
    try:
        return manufactured_on.replace(year=manufactured_on.year + max_age_years)
    except ValueError:  # 29 February ages out on 28 February.
        return manufactured_on.replace(year=manufactured_on.year + max_age_years, day=28)


def life_used_bp(used: int, limit: int) -> int:
    """Life consumed as basis points of a limit (cycles or days)."""
    bounded_int(used, "used", minimum=0, maximum=100_000_000)
    bounded_int(limit, "limit", minimum=1, maximum=100_000_000)
    return _round_half_up(used * 10_000, limit)


# ----------------------------------------------------------------- fetchers


def _system_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM flying_systems WHERE code = ?",
        (clean_code(code, "system code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying system {code} not found", code="flying_system_not_found")
    return dict(row)


def _hardware_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM flying_hardware WHERE code = ?",
        (clean_code(code, "hardware code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying hardware {code} not found", code="flying_hardware_not_found")
    return dict(row)


def _operator_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM flying_operators o"
        " JOIN people pe ON pe.id = o.person_id WHERE o.code = ?",
        (clean_code(code, "operator code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying operator {code} not found", code="flying_operator_not_found")
    return dict(row)


def _plot_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, pr.code AS production_code, pr.status AS production_status,"
        " op.code AS operator_code, op.name AS operator_name,"
        " rg.code AS rigger_code, rg.name AS rigger_name"
        " FROM flying_plots w"
        " JOIN productions pr ON pr.id = w.production_id"
        " LEFT JOIN people op ON op.id = w.operator_person_id"
        " LEFT JOIN people rg ON rg.id = w.rigger_person_id WHERE w.code = ?",
        (clean_code(code, "plot code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying plot {code} not found", code="flying_plot_not_found")
    return dict(row)


def _performer_record(conn: sqlite3.Connection, performer_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, w.code AS plot_code, w.status AS plot_status,"
        " pe.code AS person_code, pe.name AS person_name, pe.status AS person_status,"
        " h.code AS harness_code, h.status AS harness_status,"
        " h.rated_load_kg_x10 AS harness_rated_load_kg_x10,"
        " h.inspection_expires_on AS harness_inspection_expires_on"
        " FROM flying_performers f"
        " JOIN flying_plots w ON w.id = f.plot_id"
        " JOIN people pe ON pe.id = f.person_id"
        " JOIN flying_hardware h ON h.id = f.harness_id WHERE f.id = ?",
        (performer_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"flying performer #{performer_id} not found", code="flying_performer_not_found"
        )
    return dict(row)


def _cue_record(conn: sqlite3.Connection, cue_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS plot_code, w.safety_factor_x10,"
        " s.code AS system_code, s.kind AS system_kind, s.status AS system_status,"
        " s.rated_capacity_kg_x10 AS system_rated_capacity_kg_x10,"
        " s.max_speed_m_s_x100 AS system_max_speed_m_s_x100,"
        " s.track_length_m_x10 AS system_track_length_m_x10,"
        " s.inspection_due_on AS system_inspection_due_on,"
        " pe.code AS performer_code, pe.name AS performer_name"
        " FROM flying_cues c"
        " JOIN flying_plots w ON w.id = c.plot_id"
        " JOIN flying_systems s ON s.id = c.system_id"
        " JOIN flying_performers f ON f.id = c.performer_id"
        " JOIN people pe ON pe.id = f.person_id WHERE c.id = ?",
        (cue_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying cue #{cue_id} not found", code="flying_cue_not_found")
    return dict(row)


def _check_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, w.code AS plot_code FROM flying_checks k"
        " JOIN flying_plots w ON w.id = k.plot_id WHERE k.code = ?",
        (clean_code(code, "check code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying check {code} not found", code="flying_check_not_found")
    return dict(row)


def _signoff_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT g.*, w.code AS plot_code, pe.code AS performer_code,"
        " pe.name AS performer_name FROM flying_signoffs g"
        " JOIN flying_plots w ON w.id = g.plot_id"
        " JOIN flying_performers f ON f.id = g.performer_id"
        " JOIN people pe ON pe.id = f.person_id WHERE g.code = ?",
        (clean_code(code, "signoff code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying sign-off {code} not found", code="flying_signoff_not_found")
    return dict(row)


def _flight_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT u.*, w.code AS plot_code, pr.code AS production_code"
        " FROM flying_flights u"
        " JOIN flying_plots w ON w.id = u.plot_id"
        " JOIN productions pr ON pr.id = w.production_id WHERE u.code = ?",
        (clean_code(code, "flight code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying flight {code} not found", code="flying_flight_not_found")
    return dict(row)


def _asset_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Normalise the system/hardware columns of a joined row."""
    view = dict(row)
    view["asset_kind"] = "system" if row.get("system_id") is not None else "hardware"
    view["asset_code"] = row.get("system_code") or row.get("hardware_code")
    return view


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, w.code AS plot_code, s.code AS system_code,"
        " h.code AS hardware_code FROM flying_incidents i"
        " LEFT JOIN flying_plots w ON w.id = i.plot_id"
        " LEFT JOIN flying_systems s ON s.id = i.system_id"
        " LEFT JOIN flying_hardware h ON h.id = i.hardware_id WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying incident {code} not found", code="flying_incident_not_found")
    return _asset_fields(dict(row))


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, s.code AS system_code, h.code AS hardware_code"
        " FROM flying_maintenance m"
        " LEFT JOIN flying_systems s ON s.id = m.system_id"
        " LEFT JOIN flying_hardware h ON h.id = m.hardware_id WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"flying maintenance {code} not found", code="flying_maintenance_not_found"
        )
    return _asset_fields(dict(row))


def _hire_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT y.*, s.code AS system_code, h.code AS hardware_code"
        " FROM flying_hires y"
        " LEFT JOIN flying_systems s ON s.id = y.system_id"
        " LEFT JOIN flying_hardware h ON h.id = y.hardware_id WHERE y.code = ?",
        (clean_code(code, "hire code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"flying hire {code} not found", code="flying_hire_not_found")
    return _asset_fields(dict(row))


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


def _asset_record(conn: sqlite3.Connection, asset_kind: str, code: str) -> dict[str, Any]:
    choice(asset_kind, ASSET_KINDS, "asset_kind")
    if asset_kind == "system":
        return _system_record(conn, code)
    return _hardware_record(conn, code)


def _refuse_retired_plot(plot: dict[str, Any], what: str) -> None:
    if plot["status"] == "retired":
        raise StateError(
            f"flying plot {plot['code']} is retired; no new {what}",
            code="flying_plot_retired",
        )


def _refuse_frozen_plot(plot: dict[str, Any], what: str) -> None:
    """Approved plots are frozen; retired plots take nothing new."""
    _refuse_retired_plot(plot, what)
    if plot["status"] == "approved":
        raise StateError(
            f"flying plot {plot['code']} is approved and frozen; no new {what}",
            code="flying_plot_approved",
        )


def _drop_approved_plot(
    conn: sqlite3.Connection, actor: str, plot: dict[str, Any], reason: str
) -> bool:
    """Drop an approved plot back to risk_assessed; call inside mutate."""
    if plot["status"] != "approved":
        return False
    conn.execute(
        "UPDATE flying_plots SET status = 'risk_assessed', approved_by = '' WHERE id = ?",
        (plot["id"],),
    )
    audit.record(
        conn,
        actor,
        "flying.plot_unapproved",
        "flying_plot",
        int(plot["id"]),
        {"code": plot["code"], "reason": reason, "was_approved_by": plot["approved_by"]},
    )
    return True


def _plots_touching(
    conn: sqlite3.Connection,
    *,
    system_id: int | None = None,
    hardware_id: int | None = None,
) -> list[dict[str, Any]]:
    """Approved plots whose cues, performers or load paths use an asset."""
    clauses: list[str] = []
    params: list[Any] = []
    if system_id is not None:
        clauses.append("c.system_id = ?")
        params.append(system_id)
    if hardware_id is not None:
        clauses.append(
            "(f.harness_id = ? OR EXISTS (SELECT 1 FROM flying_cue_hardware ch"
            " WHERE ch.cue_id = c.id AND ch.hardware_id = ?))"
        )
        params.extend([hardware_id, hardware_id])
    if not clauses:
        return []
    where = " OR ".join(clauses)
    rows = conn.execute(
        "SELECT DISTINCT w.code FROM flying_plots w"
        " JOIN flying_cues c ON c.plot_id = w.id"
        " JOIN flying_performers f ON f.id = c.performer_id"
        f" WHERE w.status = 'approved' AND ({where}) ORDER BY w.code",
        params,
    ).fetchall()
    return [_plot_record(conn, str(row["code"])) for row in rows]


def _drop_plots_touching(
    conn: sqlite3.Connection,
    actor: str,
    reason: str,
    *,
    system_id: int | None = None,
    hardware_id: int | None = None,
    also: dict[str, Any] | None = None,
) -> list[str]:
    """Drop approved plots an asset (and optionally one plot) touches."""
    candidates = _plots_touching(conn, system_id=system_id, hardware_id=hardware_id)
    if also is not None and all(int(also["id"]) != int(other["id"]) for other in candidates):
        candidates.append(also)
    dropped: list[str] = []
    for candidate in candidates:
        if _drop_approved_plot(conn, actor, candidate, reason):
            dropped.append(str(candidate["code"]))
    return dropped


_EXISTS_CODES = {
    "flying_systems": "flying_system_exists",
    "flying_hardware": "flying_hardware_exists",
    "flying_operators": "flying_operator_exists",
    "flying_plots": "flying_plot_exists",
    "flying_checks": "flying_check_exists",
    "flying_signoffs": "flying_signoff_exists",
    "flying_flights": "flying_flight_exists",
    "flying_incidents": "flying_incident_exists",
    "flying_maintenance": "flying_maintenance_exists",
    "flying_hires": "flying_hire_exists",
}


def _unique_code(conn: sqlite3.Connection, table: str, code: str, label: str) -> None:
    # ``table`` is always one of this module's own literals.
    if conn.execute(f"SELECT id FROM {table} WHERE code = ?", (code,)).fetchone():
        raise ConflictError(f"{label} {code} already exists", code=_EXISTS_CODES[table])


def _maintenance_totals(
    conn: sqlite3.Connection, asset_kind: str, asset_id: int
) -> tuple[int, dict[str, int]]:
    """Completed maintenance spend for one asset, total and per kind."""
    column = _ASSET_COLUMNS[asset_kind]
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    rows = conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        f" FROM flying_maintenance WHERE {column} = ? AND status = 'done'"
        " GROUP BY kind",
        (asset_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def _open_incident_count(conn: sqlite3.Connection, asset_kind: str, asset_id: int) -> int:
    column = _ASSET_COLUMNS[asset_kind]
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM flying_incidents WHERE {column} = ?"
        " AND status IN ('open', 'under_review')",
        (asset_id,),
    ).fetchone()
    return int(row["n"])


# ------------------------------------------------------------------ systems


def _system_view(conn: sqlite3.Connection, system: dict[str, Any]) -> dict[str, Any]:
    view = dict(system)
    view["allowable_at_default_factor_kg_x10"] = allowable_load_kg_x10(
        int(view["rated_capacity_kg_x10"]), DEFAULT_SAFETY_FACTOR_X10
    )
    total, by_kind = _maintenance_totals(conn, "system", int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "system", int(view["id"]))
    row = conn.execute(
        "SELECT COUNT(DISTINCT c.plot_id) AS plots, COUNT(*) AS cues"
        " FROM flying_cues c WHERE c.system_id = ?",
        (view["id"],),
    ).fetchone()
    view["plot_count"] = int(row["plots"])
    view["cue_count"] = int(row["cues"])
    return view


def add_system(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kind: str,
    track_length_m_x10: int = 0,
    drum_diameter_mm: int = 0,
    rated_capacity_kg_x10: int,
    max_speed_m_s_x100: int,
    inspection_due_on: str,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one track, winch or drum, active and inspected.

    A track states its length; a drum (and a winch winding onto
    one) states its drum diameter. Ratings are minimum breaking
    strengths in tenths of a kilogram.
    """
    actor = require_actor(actor)
    system_code = clean_code(code, "system code")
    choice(kind, SYSTEM_KINDS, "kind")
    bounded_int(track_length_m_x10, "track_length_m_x10", minimum=0, maximum=1_000_000)
    bounded_int(drum_diameter_mm, "drum_diameter_mm", minimum=0, maximum=100_000)
    bounded_int(rated_capacity_kg_x10, "rated_capacity_kg_x10", minimum=1, maximum=1_000_000)
    bounded_int(max_speed_m_s_x100, "max_speed_m_s_x100", minimum=1, maximum=100_000)
    if kind == "track" and track_length_m_x10 < 1:
        raise ValidationError(
            "a track system must state its track_length_m_x10",
            code="flying_track_length_required",
        )
    if kind == "drum" and drum_diameter_mm < 1:
        raise ValidationError(
            "a drum system must state its drum_diameter_mm",
            code="flying_drum_diameter_required",
        )
    due = parse_date(inspection_due_on, "inspection_due_on")
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        _unique_code(conn, "flying_systems", system_code, "flying system")
        cursor = conn.execute(
            "INSERT INTO flying_systems (code, name, kind, track_length_m_x10,"
            " drum_diameter_mm, rated_capacity_kg_x10, max_speed_m_s_x100,"
            " inspection_due_on, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                system_code,
                clean_text(name, "name"),
                kind,
                track_length_m_x10,
                drum_diameter_mm,
                rated_capacity_kg_x10,
                max_speed_m_s_x100,
                due.isoformat(),
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "flying.system_add",
            "flying_system",
            int(cursor.lastrowid or 0),
            {"code": system_code, "kind": kind, "rated_capacity_kg_x10": rated_capacity_kg_x10},
        )
    return get_system(conn, system_code)


def get_system(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One system with spend, incidents and cue usage."""
    return _system_view(conn, _system_record(conn, code))


def list_systems(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Systems by code, optionally filtered."""
    if kind is not None:
        choice(kind, SYSTEM_KINDS, "kind")
    if status is not None:
        choice(status, SYSTEM_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM flying_systems {where} ORDER BY code", params).fetchall()
    return [get_system(conn, str(row["code"])) for row in rows]


def _retire_asset(
    conn: sqlite3.Connection, actor: str, asset_kind: str, code: str
) -> dict[str, Any]:
    """Retire a system or component; terminal, never while out."""
    actor = require_actor(actor)
    asset = _asset_record(conn, asset_kind, code)
    table = _ASSET_TABLES[asset_kind]
    column = _ASSET_COLUMNS[asset_kind]
    if asset["status"] == "retired":
        raise StateError(
            f"flying {asset_kind} {asset['code']} is already retired", code="no_change"
        )
    hire = conn.execute(
        f"SELECT code FROM flying_hires WHERE {column} = ? AND status = 'out'",
        (asset["id"],),
    ).fetchone()
    if hire is not None:
        raise StateError(
            f"flying {asset_kind} {asset['code']} is out on hire {hire['code']}",
            code="flying_asset_on_hire",
        )
    job = conn.execute(
        f"SELECT code FROM flying_maintenance WHERE {column} = ?" " AND status = 'in_progress'",
        (asset["id"],),
    ).fetchone()
    if job is not None:
        raise StateError(
            f"flying {asset_kind} {asset['code']} has maintenance" f" {job['code']} in progress",
            code="flying_asset_in_maintenance",
        )
    with mutate(conn):
        conn.execute(f"UPDATE {table} SET status = 'retired' WHERE id = ?", (asset["id"],))
        dropped = _drop_plots_touching(
            conn,
            actor,
            f"{asset_kind} {asset['code']} retired",
            system_id=int(asset["id"]) if asset_kind == "system" else None,
            hardware_id=int(asset["id"]) if asset_kind == "hardware" else None,
        )
        audit.record(
            conn,
            actor,
            f"flying.{asset_kind}_retire",
            f"flying_{asset_kind}",
            int(asset["id"]),
            {"code": asset["code"], "from": asset["status"], "plots_unapproved": dropped},
        )
    if asset_kind == "system":
        return get_system(conn, code)
    return get_hardware(conn, code)


def retire_system(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a system from any live state; retirement is terminal."""
    return _retire_asset(conn, actor, "system", code)


# ----------------------------------------------------------------- hardware


def _hardware_life(hardware: dict[str, Any], as_of: date) -> dict[str, Any]:
    """Age and cycle life of one component on ``as_of``."""
    made = parse_date(str(hardware["manufactured_on"]))
    retires = retirement_date(made, int(hardware["max_age_years"]))
    age_days = max(0, (as_of - made).days)
    life_days = max(1, (retires - made).days)
    cycles = int(hardware["cycles_used"])
    max_cycles = int(hardware["max_cycles"])
    return {
        "retires_on": retires.isoformat(),
        "age_days": age_days,
        "age_life_bp": life_used_bp(min(age_days, life_days), life_days),
        "cycles_remaining": max(0, max_cycles - cycles),
        "cycle_life_bp": life_used_bp(min(cycles, max_cycles), max_cycles),
        "age_expired": as_of >= retires,
        "cycles_exhausted": cycles >= max_cycles,
        "inspection_expired": parse_date(str(hardware["inspection_expires_on"])) < as_of,
    }


def _hardware_view(
    conn: sqlite3.Connection, hardware: dict[str, Any], as_of: date | None = None
) -> dict[str, Any]:
    view = dict(hardware)
    life = _hardware_life(view, as_of or date.today())
    view.update(life)
    view["life_state"] = (
        "retired_by_age"
        if life["age_expired"]
        else "retired_by_cycles"
        if life["cycles_exhausted"]
        else "inspection_expired"
        if life["inspection_expired"]
        else "near_limit"
        if max(int(life["age_life_bp"]), int(life["cycle_life_bp"])) > LIFE_WARNING_BP
        else "current"
    )
    total, by_kind = _maintenance_totals(conn, "hardware", int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "hardware", int(view["id"]))
    return view


def add_hardware(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    serial: str,
    kind: str,
    rated_load_kg_x10: int,
    manufactured_on: str,
    max_age_years: int = 10,
    max_cycles: int = 5000,
    cycles_used: int = 0,
    inspection_expires_on: str,
    size_label: str = "",
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one harness or load-path component, active.

    The serial is unique across the fleet: two components may
    share a code style, never an identity. A harness states its
    size label so a fit check can be judged against the body.
    """
    actor = require_actor(actor)
    hardware_code = clean_code(code, "hardware code")
    serial_text = clean_text(serial, "serial", max_length=64)
    choice(kind, HARDWARE_KINDS, "kind")
    bounded_int(rated_load_kg_x10, "rated_load_kg_x10", minimum=1, maximum=1_000_000)
    made = parse_date(manufactured_on, "manufactured_on")
    bounded_int(max_age_years, "max_age_years", minimum=1, maximum=100)
    bounded_int(max_cycles, "max_cycles", minimum=1, maximum=10_000_000)
    bounded_int(cycles_used, "cycles_used", minimum=0, maximum=10_000_000)
    if cycles_used > max_cycles:
        raise ValidationError(
            f"cycles_used {cycles_used} exceeds max_cycles {max_cycles}",
            code="flying_cycles_over_limit",
        )
    expires = parse_date(inspection_expires_on, "inspection_expires_on")
    if expires <= made:
        raise ValidationError(
            "inspection_expires_on must be after manufactured_on",
            code="flying_inspection_window",
        )
    if kind == "harness" and not size_label.strip():
        raise ValidationError(
            "a harness must state its size_label", code="flying_harness_size_required"
        )
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        _unique_code(conn, "flying_hardware", hardware_code, "flying hardware")
        clash = conn.execute(
            "SELECT code FROM flying_hardware WHERE serial = ?", (serial_text,)
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"serial {serial_text} already belongs to {clash['code']}",
                code="flying_serial_exists",
            )
        cursor = conn.execute(
            "INSERT INTO flying_hardware (code, serial, kind, rated_load_kg_x10,"
            " manufactured_on, max_age_years, max_cycles, cycles_used,"
            " inspection_expires_on, size_label, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hardware_code,
                serial_text,
                kind,
                rated_load_kg_x10,
                made.isoformat(),
                max_age_years,
                max_cycles,
                cycles_used,
                expires.isoformat(),
                clean_text(size_label, "size_label", max_length=64, allow_empty=True),
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "flying.hardware_add",
            "flying_hardware",
            int(cursor.lastrowid or 0),
            {"code": hardware_code, "serial": serial_text, "kind": kind},
        )
    return get_hardware(conn, hardware_code)


def get_hardware(
    conn: sqlite3.Connection, code: str, *, as_of: str | None = None
) -> dict[str, Any]:
    """One component with computed life, spend and incidents."""
    day = parse_date(as_of, "as_of") if as_of is not None else None
    return _hardware_view(conn, _hardware_record(conn, code), day)


def list_hardware(
    conn: sqlite3.Connection,
    *,
    kind: str | None = None,
    status: str | None = None,
    as_of: str | None = None,
) -> list[dict[str, Any]]:
    """Components by code, optionally filtered."""
    if kind is not None:
        choice(kind, HARDWARE_KINDS, "kind")
    if status is not None:
        choice(status, HARDWARE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if kind is not None:
        clauses.append("kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM flying_hardware {where} ORDER BY code", params
    ).fetchall()
    return [get_hardware(conn, str(row["code"]), as_of=as_of) for row in rows]


def retire_hardware(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a component from any live state; terminal."""
    return _retire_asset(conn, actor, "hardware", code)


def release_hardware(
    conn: sqlite3.Connection, actor: str, code: str, *, as_of: str
) -> dict[str, Any]:
    """Release quarantined hardware back to active.

    Quarantine is cleared by evidence, not by time: every
    incident against the component must be resolved, its
    inspection must be current on ``as_of``, and it must be
    inside both its age and cycle life.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    hardware = _hardware_record(conn, code)
    if hardware["status"] != "quarantined":
        raise StateError(
            f"flying hardware {hardware['code']} is {hardware['status']}," " not quarantined",
            code="flying_hardware_not_quarantined",
        )
    open_count = _open_incident_count(conn, "hardware", int(hardware["id"]))
    if open_count:
        raise StateError(
            f"flying hardware {hardware['code']} has {open_count} open"
            " incident(s); resolve them before release",
            code="flying_hardware_open_incidents",
        )
    life = _hardware_life(hardware, day)
    if life["inspection_expired"]:
        raise StateError(
            f"flying hardware {hardware['code']} inspection expired"
            f" {hardware['inspection_expires_on']}",
            code="flying_inspection_expired",
        )
    if life["age_expired"] or life["cycles_exhausted"]:
        raise StateError(
            f"flying hardware {hardware['code']} is at the end of its life"
            f" (retires {life['retires_on']}, cycles"
            f" {hardware['cycles_used']}/{hardware['max_cycles']})",
            code="flying_hardware_life_exhausted",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_hardware SET status = 'active' WHERE id = ?",
            (hardware["id"],),
        )
        audit.record(
            conn,
            actor,
            "flying.hardware_release",
            "flying_hardware",
            int(hardware["id"]),
            {"code": hardware["code"], "as_of": day.isoformat()},
        )
    return get_hardware(conn, code, as_of=day.isoformat())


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
    """Certify one active person as flying operator or rigger."""
    actor = require_actor(actor)
    operator_code = clean_code(code, "operator code")
    choice(role, OPERATOR_ROLES, "role")
    certified = parse_date(certified_on, "certified_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= certified:
        raise ValidationError("expires_on must be after certified_on", code="certification_window")
    person = _active_person(conn, person_code, role)
    with mutate(conn):
        _unique_code(conn, "flying_operators", operator_code, "flying operator")
        clash = conn.execute(
            "SELECT code FROM flying_operators WHERE person_id = ? AND role = ?",
            (person["id"], role),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds a {role} certification" f" ({clash['code']})",
                code="flying_operator_exists",
            )
        cursor = conn.execute(
            "INSERT INTO flying_operators (code, person_id, role, certified_on,"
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
            "flying.operator_add",
            "flying_operator",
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
        " pe.status AS person_status FROM flying_operators o"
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
            f"flying operator {operator['code']} is already suspended", code="no_change"
        )
    if operator["status"] == "expired":
        raise StateError(
            f"flying operator {operator['code']} is expired",
            code="flying_operator_expired",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_operators SET status = 'suspended' WHERE id = ?",
            (operator["id"],),
        )
        audit.record(
            conn,
            actor,
            "flying.operator_suspend",
            "flying_operator",
            int(operator["id"]),
            {"code": operator["code"], "person": operator["person_code"], "role": operator["role"]},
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
        raise StateError(f"flying operator {operator['code']} is already active", code="no_change")
    if parse_date(str(operator["expires_on"])) < day:
        with mutate(conn):
            conn.execute(
                "UPDATE flying_operators SET status = 'expired' WHERE id = ?",
                (operator["id"],),
            )
            audit.record(
                conn,
                actor,
                "flying.operator_expire",
                "flying_operator",
                int(operator["id"]),
                {"code": operator["code"], "as_of": day.isoformat()},
            )
        raise StateError(
            f"flying operator {operator['code']} expired {operator['expires_on']};"
            " recertification is a new record",
            code="flying_operator_expired",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_operators SET status = 'active' WHERE id = ?", (operator["id"],)
        )
        audit.record(
            conn,
            actor,
            "flying.operator_reactivate",
            "flying_operator",
            int(operator["id"]),
            {"code": operator["code"], "as_of": day.isoformat()},
        )
    return get_operator(conn, code)


def _certification(conn: sqlite3.Connection, person_id: int, role: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM flying_operators o"
        " JOIN people pe ON pe.id = o.person_id"
        " WHERE o.person_id = ? AND o.role = ?",
        (person_id, role),
    ).fetchone()
    return dict(row) if row is not None else None


def _crew_blockers(
    conn: sqlite3.Connection, plot: dict[str, Any], as_of: date
) -> list[dict[str, str]]:
    """Why the plot's named operator or rigger does not count."""
    blockers: list[dict[str, str]] = []
    for role, person_id, person_code in (
        ("operator", plot["operator_person_id"], plot["operator_code"]),
        ("rigger", plot["rigger_person_id"], plot["rigger_code"]),
    ):
        if person_id is None:
            blockers.append({"code": f"no_{role}", "message": f"no certified {role} assigned"})
            continue
        record = _certification(conn, int(person_id), role)
        if record is None:
            blockers.append(
                {
                    "code": f"{role}_uncertified",
                    "message": f"{role} {person_code} holds no {role} certification",
                }
            )
            continue
        state = _certification_state(record, as_of)
        if state != "current":
            blockers.append(
                {
                    "code": f"{role}_{state}",
                    "message": (
                        f"{role} {record['person_code']} certification is {state}"
                        f" (expires {record['expires_on']})"
                    ),
                }
            )
        elif record["person_status"] != "active":
            blockers.append(
                {
                    "code": f"{role}_inactive",
                    "message": f"{role} {record['person_code']} is inactive",
                }
            )
    if (
        plot["operator_person_id"] is not None
        and plot["operator_person_id"] == plot["rigger_person_id"]
    ):
        blockers.append(
            {
                "code": "operator_is_rigger",
                "message": "the operator and rigger are the same person",
            }
        )
    return blockers


# -------------------------------------------------------------------- plots


def add_plot(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    safety_factor_x10: int = DEFAULT_SAFETY_FACTOR_X10,
    ceiling_height_m_x10: int = 150,
    operator_code: str | None = None,
    rigger_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Open a flying plot in draft for one production."""
    actor = require_actor(actor)
    plot_code = clean_code(code, "plot code")
    bounded_int(safety_factor_x10, "safety_factor_x10", minimum=10, maximum=200)
    bounded_int(ceiling_height_m_x10, "ceiling_height_m_x10", minimum=1, maximum=10_000)
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    crew: dict[str, tuple[int | None, str | None]] = {}
    for role, person_code in (("operator", operator_code), ("rigger", rigger_code)):
        if person_code is None:
            crew[role] = (None, None)
        else:
            person = _active_person(conn, person_code, role)
            crew[role] = (int(person["id"]), str(person["code"]))
    if crew["operator"][0] is not None and crew["operator"][0] == crew["rigger"][0]:
        raise ValidationError(
            "the operator and rigger must be different people",
            code="flying_operator_is_rigger",
        )
    with mutate(conn):
        _unique_code(conn, "flying_plots", plot_code, "flying plot")
        cursor = conn.execute(
            "INSERT INTO flying_plots (code, production_id, title,"
            " safety_factor_x10, ceiling_height_m_x10, operator_person_id,"
            " rigger_person_id, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plot_code,
                production["id"],
                clean_text(title, "title"),
                safety_factor_x10,
                ceiling_height_m_x10,
                crew["operator"][0],
                crew["rigger"][0],
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "flying.plot_add",
            "flying_plot",
            int(cursor.lastrowid or 0),
            {
                "code": plot_code,
                "production": production["code"],
                "operator": crew["operator"][1],
                "rigger": crew["rigger"][1],
            },
        )
    return get_plot(conn, plot_code)


def get_plot(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One plot with its performers, cues and load summary."""
    plot = _plot_record(conn, code)
    plot["performers"] = list_performers(conn, plot_code=str(plot["code"]))
    plot["cues"] = list_cues(conn, plot_code=str(plot["code"]))
    plot["performer_count"] = len(plot["performers"])
    plot["cue_count"] = len(plot["cues"])
    plot["peak_dynamic_load_kg_x10"] = max(
        (int(cue["dynamic_load_kg_x10"]) for cue in plot["cues"]), default=0
    )
    plot["peak_utilisation_bp"] = max(
        (int(cue["utilisation_bp"]) for cue in plot["cues"]), default=0
    )
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM flying_incidents WHERE plot_id = ?"
        " AND status IN ('open', 'under_review')",
        (plot["id"],),
    ).fetchone()
    plot["open_incident_count"] = int(row["n"])
    flights = conn.execute(
        "SELECT COALESCE(SUM(flights_count), 0) AS flights,"
        " COALESCE(SUM(operator_fee_cents), 0) AS fees"
        " FROM flying_flights WHERE plot_id = ?",
        (plot["id"],),
    ).fetchone()
    plot["flights_count"] = int(flights["flights"])
    plot["flight_fee_cents"] = int(flights["fees"])
    return plot


def list_plots(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Plots by code, optionally filtered."""
    if status is not None:
        choice(status, PLOT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM flying_plots {where} ORDER BY code", params).fetchall()
    return [get_plot(conn, str(row["code"])) for row in rows]


def set_plot_crew(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    role: str,
    person_code: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Name the plot's certified operator or rigger.

    The person must hold a certification for that role; with
    ``as_of`` it must also be current on that date. Assessment,
    approval and readiness re-check currency on their own dates
    either way. An approved plot's crew cannot be swapped under
    its approval, and operator and rigger stay different people.
    """
    actor = require_actor(actor)
    choice(role, OPERATOR_ROLES, "role")
    day = parse_date(as_of, "as_of") if as_of is not None else None
    plot = _plot_record(conn, code)
    _refuse_frozen_plot(plot, "crew changes")
    person = _active_person(conn, person_code, role)
    other_id = plot["rigger_person_id"] if role == "operator" else plot["operator_person_id"]
    if other_id is not None and int(other_id) == int(person["id"]):
        raise StateError(
            f"{person['code']} already crews {plot['code']} in the other role",
            code="flying_operator_is_rigger",
        )
    record = _certification(conn, int(person["id"]), role)
    if record is None:
        raise StateError(
            f"{person['code']} holds no {role} certification",
            code=f"{role}_uncertified",
        )
    if day is not None:
        state = _certification_state(record, day)
        if state != "current":
            raise StateError(
                f"{role} {person['code']} certification is {state} on"
                f" {day.isoformat()} (expires {record['expires_on']})",
                code=f"{role}_{state}",
            )
    current_id = plot["operator_person_id"] if role == "operator" else plot["rigger_person_id"]
    if current_id is not None and int(current_id) == int(person["id"]):
        raise StateError(f"{person['code']} is already {role} of {plot['code']}", code="no_change")
    column = "operator_person_id" if role == "operator" else "rigger_person_id"
    was = plot["operator_code"] if role == "operator" else plot["rigger_code"]
    with mutate(conn):
        conn.execute(
            f"UPDATE flying_plots SET {column} = ? WHERE id = ?", (person["id"], plot["id"])
        )
        audit.record(
            conn,
            actor,
            "flying.plot_crew",
            "flying_plot",
            int(plot["id"]),
            {"code": plot["code"], "role": role, "person": person["code"], "was": was},
        )
    return get_plot(conn, code)


def assess_plot(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Move a draft plot to risk_assessed, prerequisites enforced.

    The named operator and rigger must be certified and current
    on ``as_of``, and the plot must have at least one performer
    and one cue to assess. A plot dropped back to
    ``risk_assessed`` by later evidence is already assessed; it
    goes through approval again.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    plot = _plot_record(conn, code)
    if plot["status"] == "risk_assessed":
        raise StateError(f"flying plot {plot['code']} is already risk assessed", code="no_change")
    _refuse_frozen_plot(plot, "assessment")
    blockers = _crew_blockers(conn, plot, day)
    if not list_performers(conn, plot_code=str(plot["code"])):
        blockers.append({"code": "no_performers", "message": "no performers to assess"})
    if not list_cues(conn, plot_code=str(plot["code"])):
        blockers.append({"code": "no_cues", "message": "no cues to assess"})
    if blockers:
        reasons = "; ".join(blocker["message"] for blocker in blockers)
        raise StateError(
            f"flying plot {plot['code']} cannot be risk assessed: {reasons}",
            code="flying_plot_not_assessable",
        )
    with mutate(conn):
        conn.execute("UPDATE flying_plots SET status = 'risk_assessed' WHERE id = ?", (plot["id"],))
        audit.record(
            conn,
            actor,
            "flying.plot_assess",
            "flying_plot",
            int(plot["id"]),
            {
                "code": plot["code"],
                "as_of": day.isoformat(),
                "operator": plot["operator_code"],
                "rigger": plot["rigger_code"],
            },
        )
    return get_plot(conn, code)


def approve_plot(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    as_of: str,
    approver: str | None = None,
) -> dict[str, Any]:
    """Approve a risk-assessed plot through the readiness gate.

    The gate is exactly :func:`readiness` on ``as_of``: no
    blockers, or no approval. The approver (the actor unless
    named otherwise) must not be the named operator -- the
    person who flies the performer does not sign it off.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    signer = clean_text(approver, "approver") if approver is not None else actor
    plot = _plot_record(conn, code)
    if plot["status"] == "approved":
        raise StateError(f"flying plot {plot['code']} is already approved", code="no_change")
    if plot["status"] != "risk_assessed":
        raise StateError(
            f"flying plot {plot['code']} is {plot['status']};"
            " only a risk-assessed plot can be approved",
            code="flying_plot_not_assessed",
        )
    if (
        plot["operator_name"] is not None
        and signer.casefold() == str(plot["operator_name"]).casefold()
    ):
        raise StateError(
            f"approver {signer} is the operator of {plot['code']};"
            " approval needs a second person",
            code="approver_is_operator",
        )
    report = readiness(conn, str(plot["code"]), as_of=day.isoformat())
    if report["blockers"]:
        reasons = "; ".join(blocker["message"] for blocker in report["blockers"])
        raise StateError(
            f"flying plot {plot['code']} is not ready to approve: {reasons}",
            code="flying_plot_not_ready",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_plots SET status = 'approved', approved_by = ? WHERE id = ?",
            (signer, plot["id"]),
        )
        audit.record(
            conn,
            actor,
            "flying.plot_approve",
            "flying_plot",
            int(plot["id"]),
            {"code": plot["code"], "as_of": day.isoformat(), "approved_by": signer},
        )
    return get_plot(conn, code)


def retire_plot(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a plot from any live state; retirement is terminal."""
    actor = require_actor(actor)
    plot = _plot_record(conn, code)
    if plot["status"] == "retired":
        raise StateError(f"flying plot {plot['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE flying_plots SET status = 'retired', approved_by = '' WHERE id = ?",
            (plot["id"],),
        )
        audit.record(
            conn,
            actor,
            "flying.plot_retire",
            "flying_plot",
            int(plot["id"]),
            {"code": plot["code"], "from": plot["status"]},
        )
    return get_plot(conn, code)


# --------------------------------------------------------------- performers


def _performer_view(conn: sqlite3.Connection, performer: dict[str, Any]) -> dict[str, Any]:
    view = dict(performer)
    view["flying_mass_kg_x10"] = int(view["weight_kg_x10"]) + int(view["costume_allowance_kg_x10"])
    fit_on = parse_date(str(view["fit_checked_on"]))
    view["fit_expires_on"] = (fit_on + timedelta(days=FIT_CHECK_VALID_DAYS)).isoformat()
    view["signoffs"] = _latest_signoffs(conn, int(view["id"]))
    view["progression"] = _progression(view["signoffs"])
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM flying_cues WHERE performer_id = ?", (view["id"],)
    ).fetchone()
    view["cue_count"] = int(row["n"])
    return view


def _latest_signoffs(
    conn: sqlite3.Connection, performer_id: int
) -> dict[str, dict[str, Any] | None]:
    """Latest sign-off per stage; a later failure revokes a pass."""
    latest: dict[str, dict[str, Any] | None] = {stage: None for stage in SIGNOFF_STAGES}
    rows = conn.execute(
        "SELECT * FROM flying_signoffs WHERE performer_id = ?" " ORDER BY signed_on, id",
        (performer_id,),
    ).fetchall()
    for row in rows:
        latest[str(row["stage"])] = dict(row)
    return latest


def _progression(signoffs: dict[str, dict[str, Any] | None]) -> str:
    """Highest contiguous passed stage: none/ground/low/full."""
    reached = "none"
    for stage in SIGNOFF_STAGES:
        record = signoffs[stage]
        if record is None or record["result"] != "pass":
            break
        reached = stage
    return reached


def add_performer(
    conn: sqlite3.Connection,
    actor: str,
    *,
    plot_code: str,
    person_code: str,
    harness_code: str,
    weight_kg_x10: int,
    costume_allowance_kg_x10: int = 0,
    fit_checked_on: str,
    fit_result: str = "pass",
    fit_checked_by: str,
    notes: str = "",
) -> dict[str, Any]:
    """Cast one performer into a plot, weighed and harness-fitted.

    The harness must be an active harness-kind component, one
    harness flies one performer per plot, and the fit check is
    recorded with its checker -- a failed fit is recorded too,
    and blocks the gate until a passing recheck replaces it.
    """
    actor = require_actor(actor)
    choice(fit_result, SIGNOFF_RESULTS, "fit_result")
    bounded_int(weight_kg_x10, "weight_kg_x10", minimum=1, maximum=10_000)
    bounded_int(costume_allowance_kg_x10, "costume_allowance_kg_x10", minimum=0, maximum=10_000)
    fit_on = parse_date(fit_checked_on, "fit_checked_on")
    plot = _plot_record(conn, plot_code)
    _refuse_frozen_plot(plot, "performers")
    person = _active_person(conn, person_code, "performer")
    harness = _hardware_record(conn, harness_code)
    if harness["kind"] != "harness":
        raise ValidationError(
            f"{harness['code']} is a {harness['kind']}, not a harness",
            code="flying_not_a_harness",
        )
    if harness["status"] != "active":
        raise StateError(
            f"harness {harness['code']} is {harness['status']}",
            code="flying_hardware_not_active",
        )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM flying_performers WHERE plot_id = ? AND person_id = ?",
            (plot["id"], person["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already flies in {plot['code']}",
                code="flying_performer_exists",
            )
        shared = conn.execute(
            "SELECT pe.code AS person_code FROM flying_performers f"
            " JOIN people pe ON pe.id = f.person_id"
            " WHERE f.plot_id = ? AND f.harness_id = ? AND f.status = 'active'",
            (plot["id"], harness["id"]),
        ).fetchone()
        if shared is not None:
            raise ConflictError(
                f"harness {harness['code']} already flies {shared['person_code']}"
                f" in {plot['code']}",
                code="flying_harness_shared",
            )
        cursor = conn.execute(
            "INSERT INTO flying_performers (plot_id, person_id, harness_id,"
            " weight_kg_x10, costume_allowance_kg_x10, fit_checked_on,"
            " fit_result, fit_checked_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plot["id"],
                person["id"],
                harness["id"],
                weight_kg_x10,
                costume_allowance_kg_x10,
                fit_on.isoformat(),
                fit_result,
                clean_text(fit_checked_by, "fit_checked_by"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        performer_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "flying.performer_add",
            "flying_performer",
            performer_id,
            {
                "plot": plot["code"],
                "person": person["code"],
                "harness": harness["code"],
                "weight_kg_x10": weight_kg_x10,
                "fit_result": fit_result,
            },
        )
    return _performer_view(conn, _performer_record(conn, performer_id))


def list_performers(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    person_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Performers by plot and person, optionally filtered."""
    if status is not None:
        choice(status, PERFORMER_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if plot_code is not None:
        clauses.append("f.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
    if person_code is not None:
        clauses.append("f.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if status is not None:
        clauses.append("f.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT f.id FROM flying_performers f"
        " JOIN flying_plots w ON w.id = f.plot_id"
        " JOIN people pe ON pe.id = f.person_id"
        f" {where} ORDER BY w.code, pe.code",
        params,
    ).fetchall()
    return [_performer_view(conn, _performer_record(conn, int(row["id"]))) for row in rows]


def record_fit_check(
    conn: sqlite3.Connection,
    actor: str,
    plot_code: str,
    person_code: str,
    *,
    weight_kg_x10: int | None = None,
    costume_allowance_kg_x10: int | None = None,
    fit_checked_on: str,
    fit_result: str,
    fit_checked_by: str,
) -> dict[str, Any]:
    """Recheck a performer's harness fit (and reweigh if stated).

    The newest fit check governs the gate; a failed recheck on
    an approved plot drops its approval at once.
    """
    actor = require_actor(actor)
    choice(fit_result, SIGNOFF_RESULTS, "fit_result")
    if weight_kg_x10 is not None:
        bounded_int(weight_kg_x10, "weight_kg_x10", minimum=1, maximum=10_000)
    if costume_allowance_kg_x10 is not None:
        bounded_int(costume_allowance_kg_x10, "costume_allowance_kg_x10", minimum=0, maximum=10_000)
    fit_on = parse_date(fit_checked_on, "fit_checked_on")
    plot = _plot_record(conn, plot_code)
    _refuse_retired_plot(plot, "fit checks")
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM flying_performers WHERE plot_id = ? AND person_id = ?",
        (plot["id"], person["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} does not fly in {plot['code']}",
            code="flying_performer_not_found",
        )
    performer = _performer_record(conn, int(row["id"]))
    if fit_on < parse_date(str(performer["fit_checked_on"])):
        raise ValidationError(
            f"fit_checked_on {fit_on.isoformat()} predates the current"
            f" check {performer['fit_checked_on']}",
            code="flying_fit_check_backdated",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_performers SET fit_checked_on = ?, fit_result = ?,"
            " fit_checked_by = ?, weight_kg_x10 = COALESCE(?, weight_kg_x10),"
            " costume_allowance_kg_x10 = COALESCE(?, costume_allowance_kg_x10)"
            " WHERE id = ?",
            (
                fit_on.isoformat(),
                fit_result,
                clean_text(fit_checked_by, "fit_checked_by"),
                weight_kg_x10,
                costume_allowance_kg_x10,
                performer["id"],
            ),
        )
        dropped = []
        if fit_result == "fail":
            dropped = _drop_plots_touching(
                conn, actor, f"fit check failed for {person['code']}", also=plot
            )
        audit.record(
            conn,
            actor,
            "flying.fit_check",
            "flying_performer",
            int(performer["id"]),
            {
                "plot": plot["code"],
                "person": person["code"],
                "fit_result": fit_result,
                "plots_unapproved": dropped,
            },
        )
    return _performer_view(conn, _performer_record(conn, int(performer["id"])))


def withdraw_performer(
    conn: sqlite3.Connection, actor: str, plot_code: str, person_code: str
) -> dict[str, Any]:
    """Withdraw a performer who flies no cues; their harness frees."""
    actor = require_actor(actor)
    plot = _plot_record(conn, plot_code)
    _refuse_frozen_plot(plot, "performer changes")
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM flying_performers WHERE plot_id = ? AND person_id = ?",
        (plot["id"], person["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} does not fly in {plot['code']}",
            code="flying_performer_not_found",
        )
    performer = _performer_record(conn, int(row["id"]))
    if performer["status"] == "withdrawn":
        raise StateError(
            f"{person['code']} is already withdrawn from {plot['code']}", code="no_change"
        )
    cues = conn.execute(
        "SELECT COUNT(*) AS n FROM flying_cues WHERE performer_id = ?",
        (performer["id"],),
    ).fetchone()
    if int(cues["n"]):
        raise StateError(
            f"{person['code']} flies {cues['n']} cue(s) in {plot['code']};"
            " a cued performer cannot withdraw",
            code="flying_performer_cued",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_performers SET status = 'withdrawn' WHERE id = ?",
            (performer["id"],),
        )
        audit.record(
            conn,
            actor,
            "flying.performer_withdraw",
            "flying_performer",
            int(performer["id"]),
            {"plot": plot["code"], "person": person["code"]},
        )
    return _performer_view(conn, _performer_record(conn, int(performer["id"])))


# --------------------------------------------------------------------- cues


def _cue_hardware(conn: sqlite3.Connection, cue_id: int) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT ch.*, h.code AS hardware_code, h.kind AS hardware_kind,"
        " h.status AS hardware_status, h.rated_load_kg_x10,"
        " h.inspection_expires_on, h.manufactured_on, h.max_age_years,"
        " h.max_cycles, h.cycles_used"
        " FROM flying_cue_hardware ch"
        " JOIN flying_hardware h ON h.id = ch.hardware_id"
        " WHERE ch.cue_id = ? ORDER BY ch.role, h.code",
        (cue_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _cue_view(conn: sqlite3.Connection, cue: dict[str, Any]) -> dict[str, Any]:
    view = dict(cue)
    performer = _performer_record(conn, int(view["performer_id"]))
    view["performer_status"] = performer["status"]
    view["harness_code"] = performer["harness_code"]
    view["harness_status"] = performer["harness_status"]
    view["flying_mass_kg_x10"] = int(performer["weight_kg_x10"]) + int(
        performer["costume_allowance_kg_x10"]
    )
    view["average_speed_m_s_x100"] = average_speed_m_s_x100(
        int(view["travel_m_x10"]), int(view["duration_seconds"])
    )
    view["dynamic_factor_bp"] = dynamic_factor_bp(
        int(view["peak_speed_m_s_x100"]), int(view["ramp_seconds_x10"])
    )
    view["dynamic_load_kg_x10"] = dynamic_load_kg_x10(
        int(view["flying_mass_kg_x10"]),
        int(view["peak_speed_m_s_x100"]),
        int(view["ramp_seconds_x10"]),
    )
    view["required_rating_kg_x10"] = required_rating_kg_x10(
        int(view["dynamic_load_kg_x10"]), int(view["safety_factor_x10"])
    )
    hardware = _cue_hardware(conn, int(view["id"]))
    view["load_path"] = hardware
    links: list[tuple[str, int]] = [
        (f"system {view['system_code']}", int(view["system_rated_capacity_kg_x10"])),
        (
            f"harness {performer['harness_code']}",
            int(performer["harness_rated_load_kg_x10"]),
        ),
    ]
    links.extend(
        (f"{item['hardware_kind']} {item['hardware_code']}", int(item["rated_load_kg_x10"]))
        for item in hardware
    )
    weakest_label, weakest = min(links, key=lambda link: link[1])
    view["weakest_link"] = weakest_label
    view["weakest_rating_kg_x10"] = weakest
    view["allowable_load_kg_x10"] = allowable_load_kg_x10(weakest, int(view["safety_factor_x10"]))
    view["utilisation_bp"] = utilisation_bp(int(view["required_rating_kg_x10"]), weakest)
    view["load_ok"] = int(view["required_rating_kg_x10"]) <= weakest
    view["end_offset_seconds"] = int(view["start_offset_seconds"]) + int(view["duration_seconds"])
    return view


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    *,
    plot_code: str,
    person_code: str,
    system_code: str,
    sequence: int,
    description: str,
    travel_m_x10: int,
    height_m_x10: int,
    peak_speed_m_s_x100: int,
    ramp_seconds_x10: int = 10,
    duration_seconds: int,
    start_offset_seconds: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Add one flight cue, kinematically and structurally checked.

    The performer must fly in the plot and the system must be
    active. Average speed may not exceed peak speed, peak speed
    may not exceed the system maximum, travel may not exceed a
    track's length, height may not exceed the plot ceiling, and
    neither the performer nor the system may be double-booked
    in the cue timeline. The load gate itself is judged at
    readiness, once the load path is rigged.
    """
    actor = require_actor(actor)
    bounded_int(sequence, "sequence", minimum=1, maximum=100_000)
    bounded_int(travel_m_x10, "travel_m_x10", minimum=0, maximum=1_000_000)
    bounded_int(height_m_x10, "height_m_x10", minimum=1, maximum=10_000)
    bounded_int(peak_speed_m_s_x100, "peak_speed_m_s_x100", minimum=1, maximum=100_000)
    bounded_int(ramp_seconds_x10, "ramp_seconds_x10", minimum=1, maximum=100_000)
    bounded_int(duration_seconds, "duration_seconds", minimum=1, maximum=86_400)
    bounded_int(start_offset_seconds, "start_offset_seconds", minimum=0, maximum=604_800)
    plot = _plot_record(conn, plot_code)
    _refuse_frozen_plot(plot, "cues")
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM flying_performers WHERE plot_id = ? AND person_id = ?",
        (plot["id"], person["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} does not fly in {plot['code']}",
            code="flying_performer_not_found",
        )
    performer = _performer_record(conn, int(row["id"]))
    if performer["status"] != "active":
        raise StateError(
            f"{person['code']} is withdrawn from {plot['code']}",
            code="flying_performer_withdrawn",
        )
    system = _system_record(conn, system_code)
    if system["status"] != "active":
        raise StateError(
            f"flying system {system['code']} is {system['status']}",
            code="flying_system_not_active",
        )
    if height_m_x10 > int(plot["ceiling_height_m_x10"]):
        raise ValidationError(
            f"height {height_m_x10 / 10:.1f} m exceeds the plot ceiling"
            f" {int(plot['ceiling_height_m_x10']) / 10:.1f} m",
            code="flying_cue_over_ceiling",
        )
    if peak_speed_m_s_x100 > int(system["max_speed_m_s_x100"]):
        raise ValidationError(
            f"peak speed {peak_speed_m_s_x100 / 100:.2f} m/s exceeds system"
            f" {system['code']} maximum {int(system['max_speed_m_s_x100']) / 100:.2f} m/s",
            code="flying_cue_over_system_speed",
        )
    if system["kind"] == "track" and travel_m_x10 > int(system["track_length_m_x10"]):
        raise ValidationError(
            f"travel {travel_m_x10 / 10:.1f} m exceeds track {system['code']}"
            f" length {int(system['track_length_m_x10']) / 10:.1f} m",
            code="flying_cue_over_track",
        )
    average = average_speed_m_s_x100(travel_m_x10, duration_seconds)
    if average > peak_speed_m_s_x100:
        raise ValidationError(
            f"average speed {average / 100:.2f} m/s exceeds the stated peak"
            f" {peak_speed_m_s_x100 / 100:.2f} m/s; the cue cannot be flown"
            " as written",
            code="flying_cue_speed_impossible",
        )
    existing = list_cues(conn, plot_code=str(plot["code"]))
    for other in existing:
        if int(other["sequence"]) == sequence:
            raise ConflictError(
                f"cue sequence {sequence} already exists in {plot['code']}",
                code="flying_cue_sequence_exists",
            )
        if (
            int(other["sequence"]) < sequence
            and int(other["start_offset_seconds"]) > start_offset_seconds
        ):
            raise ValidationError(
                f"cue {sequence} starts at {start_offset_seconds}s, before cue"
                f" {other['sequence']} at {other['start_offset_seconds']}s;"
                " offsets do not go backwards",
                code="flying_cue_offset_backwards",
            )
        if (
            int(other["sequence"]) > sequence
            and int(other["start_offset_seconds"]) < start_offset_seconds
        ):
            raise ValidationError(
                f"cue {sequence} starts at {start_offset_seconds}s, after cue"
                f" {other['sequence']} at {other['start_offset_seconds']}s;"
                " offsets do not go backwards",
                code="flying_cue_offset_backwards",
            )
        overlaps = (
            start_offset_seconds < int(other["end_offset_seconds"])
            and int(other["start_offset_seconds"]) < start_offset_seconds + duration_seconds
        )
        if overlaps and int(other["performer_id"]) == int(performer["id"]):
            raise ConflictError(
                f"{person['code']} already flies cue {other['sequence']}" " at that time",
                code="flying_cue_performer_overlap",
            )
        if overlaps and int(other["system_id"]) == int(system["id"]):
            raise ConflictError(
                f"system {system['code']} already flies cue" f" {other['sequence']} at that time",
                code="flying_cue_system_overlap",
            )
    with mutate(conn):
        cursor = conn.execute(
            "INSERT INTO flying_cues (plot_id, performer_id, system_id, sequence,"
            " description, travel_m_x10, height_m_x10, peak_speed_m_s_x100,"
            " ramp_seconds_x10, duration_seconds, start_offset_seconds, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plot["id"],
                performer["id"],
                system["id"],
                sequence,
                clean_text(description, "description"),
                travel_m_x10,
                height_m_x10,
                peak_speed_m_s_x100,
                ramp_seconds_x10,
                duration_seconds,
                start_offset_seconds,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        cue_id = int(cursor.lastrowid or 0)
        audit.record(
            conn,
            actor,
            "flying.cue_add",
            "flying_cue",
            cue_id,
            {
                "plot": plot["code"],
                "sequence": sequence,
                "performer": person["code"],
                "system": system["code"],
            },
        )
    return _cue_view(conn, _cue_record(conn, cue_id))


def list_cues(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    system_code: str | None = None,
    person_code: str | None = None,
) -> list[dict[str, Any]]:
    """Cues by plot and sequence, with computed loads."""
    clauses: list[str] = []
    params: list[Any] = []
    if plot_code is not None:
        clauses.append("c.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
    if system_code is not None:
        clauses.append("c.system_id = ?")
        params.append(_system_record(conn, system_code)["id"])
    if person_code is not None:
        clauses.append("f.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.id FROM flying_cues c"
        " JOIN flying_plots w ON w.id = c.plot_id"
        " JOIN flying_performers f ON f.id = c.performer_id"
        f" {where} ORDER BY w.code, c.sequence",
        params,
    ).fetchall()
    return [_cue_view(conn, _cue_record(conn, int(row["id"]))) for row in rows]


def rig_cue_hardware(
    conn: sqlite3.Connection,
    actor: str,
    *,
    plot_code: str,
    sequence: int,
    hardware_code: str,
    role: str = "primary",
) -> dict[str, Any]:
    """Rig one component into a cue's load path.

    The component must be active; the performer's own harness is
    already in the path and cannot be rigged twice. The weakest
    rating among system, harness and rigged hardware governs.
    """
    actor = require_actor(actor)
    choice(role, LOAD_PATH_ROLES, "role")
    plot = _plot_record(conn, plot_code)
    _refuse_frozen_plot(plot, "load-path hardware")
    row = conn.execute(
        "SELECT id FROM flying_cues WHERE plot_id = ? AND sequence = ?",
        (plot["id"], sequence),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"cue {sequence} not found in {plot['code']}", code="flying_cue_not_found"
        )
    cue = _cue_record(conn, int(row["id"]))
    hardware = _hardware_record(conn, hardware_code)
    if hardware["status"] != "active":
        raise StateError(
            f"flying hardware {hardware['code']} is {hardware['status']}",
            code="flying_hardware_not_active",
        )
    performer = _performer_record(conn, int(cue["performer_id"]))
    if int(hardware["id"]) == int(performer["harness_id"]):
        raise ConflictError(
            f"harness {hardware['code']} is already the performer's harness",
            code="flying_hardware_already_rigged",
        )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM flying_cue_hardware WHERE cue_id = ? AND hardware_id = ?",
            (cue["id"], hardware["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{hardware['code']} is already rigged into cue {sequence}",
                code="flying_hardware_already_rigged",
            )
        cursor = conn.execute(
            "INSERT INTO flying_cue_hardware (cue_id, hardware_id, role)" " VALUES (?, ?, ?)",
            (cue["id"], hardware["id"], role),
        )
        audit.record(
            conn,
            actor,
            "flying.cue_hardware_rig",
            "flying_cue",
            int(cue["id"]),
            {
                "plot": plot["code"],
                "sequence": sequence,
                "hardware": hardware["code"],
                "role": role,
                "link_id": int(cursor.lastrowid or 0),
            },
        )
    return _cue_view(conn, _cue_record(conn, int(cue["id"])))


# ----------------------------------------------------------------- sign-offs


def add_signoff(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plot_code: str,
    person_code: str,
    stage: str,
    result: str,
    height_m_x10: int,
    signed_on: str,
    signed_by_code: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record one rehearsal-progression sign-off for a performer.

    Stages are earned in order -- ground, then low at or under
    2.0 m, then full above 2.0 m -- and the signer must hold a
    current operator or rigger certification on the signing
    date and must not be the performer. A failing sign-off is
    recorded and revokes that stage until a later pass.
    """
    actor = require_actor(actor)
    signoff_code = clean_code(code, "signoff code")
    choice(stage, SIGNOFF_STAGES, "stage")
    choice(result, SIGNOFF_RESULTS, "result")
    bounded_int(height_m_x10, "height_m_x10", minimum=0, maximum=10_000)
    signed = parse_date(signed_on, "signed_on")
    if stage == "ground" and height_m_x10 != 0:
        raise ValidationError(
            "a ground sign-off is signed at height 0", code="flying_signoff_height"
        )
    if stage == "low" and not 1 <= height_m_x10 <= LOW_SIGNOFF_MAX_HEIGHT_M_X10:
        raise ValidationError(
            f"a low sign-off is flown above 0 and at or under"
            f" {LOW_SIGNOFF_MAX_HEIGHT_M_X10 / 10:.1f} m",
            code="flying_signoff_height",
        )
    if stage == "full" and height_m_x10 <= LOW_SIGNOFF_MAX_HEIGHT_M_X10:
        raise ValidationError(
            f"a full sign-off is flown above" f" {LOW_SIGNOFF_MAX_HEIGHT_M_X10 / 10:.1f} m",
            code="flying_signoff_height",
        )
    plot = _plot_record(conn, plot_code)
    _refuse_retired_plot(plot, "sign-offs")
    person = people.get_person(conn, person_code)
    row = conn.execute(
        "SELECT id FROM flying_performers WHERE plot_id = ? AND person_id = ?",
        (plot["id"], person["id"]),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"{person['code']} does not fly in {plot['code']}",
            code="flying_performer_not_found",
        )
    performer = _performer_record(conn, int(row["id"]))
    signer = _active_person(conn, signed_by_code, "signer")
    if int(signer["id"]) == int(person["id"]):
        raise StateError(
            "a performer cannot sign off their own progression",
            code="flying_signoff_self",
        )
    certified = False
    for role in OPERATOR_ROLES:
        record = _certification(conn, int(signer["id"]), role)
        if record is not None and _certification_state(record, signed) == "current":
            certified = True
    if not certified:
        raise StateError(
            f"{signer['code']} holds no current operator or rigger"
            f" certification on {signed.isoformat()}",
            code="flying_signer_uncertified",
        )
    latest = _latest_signoffs(conn, int(performer["id"]))
    stage_index = SIGNOFF_STAGES.index(stage)
    if stage_index > 0:
        previous = SIGNOFF_STAGES[stage_index - 1]
        prior = latest[previous]
        if prior is None or prior["result"] != "pass":
            raise StateError(
                f"{person['code']} has no current {previous} pass;"
                f" progression is ground, then low, then full",
                code="flying_signoff_progression",
            )
    with mutate(conn):
        _unique_code(conn, "flying_signoffs", signoff_code, "flying sign-off")
        cursor = conn.execute(
            "INSERT INTO flying_signoffs (code, plot_id, performer_id, stage,"
            " result, height_m_x10, signed_on, signed_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                signoff_code,
                plot["id"],
                performer["id"],
                stage,
                result,
                height_m_x10,
                signed.isoformat(),
                signer["name"],
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        dropped: list[str] = []
        if result == "fail":
            dropped = _drop_plots_touching(
                conn, actor, f"{stage} sign-off failed for {person['code']}", also=plot
            )
        audit.record(
            conn,
            actor,
            "flying.signoff_add",
            "flying_signoff",
            int(cursor.lastrowid or 0),
            {
                "code": signoff_code,
                "plot": plot["code"],
                "performer": person["code"],
                "stage": stage,
                "result": result,
                "plots_unapproved": dropped,
            },
        )
    return _signoff_record(conn, signoff_code)


def list_signoffs(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    person_code: str | None = None,
    stage: str | None = None,
) -> list[dict[str, Any]]:
    """Sign-offs by plot, performer and stage order."""
    if stage is not None:
        choice(stage, SIGNOFF_STAGES, "stage")
    clauses: list[str] = []
    params: list[Any] = []
    if plot_code is not None:
        clauses.append("g.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
    if person_code is not None:
        clauses.append("f.person_id = ?")
        params.append(people.get_person(conn, person_code)["id"])
    if stage is not None:
        clauses.append("g.stage = ?")
        params.append(stage)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT g.code FROM flying_signoffs g"
        " JOIN flying_performers f ON f.id = g.performer_id"
        f" {where} ORDER BY g.signed_on, g.id",
        params,
    ).fetchall()
    return [_signoff_record(conn, str(row["code"])) for row in rows]


# ------------------------------------------------------------------- checks


def add_check(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plot_code: str,
    kind: str,
    result: str,
    checked_at: str,
    checked_by: str,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one pre-show check; a failure drops approval."""
    actor = require_actor(actor)
    check_code = clean_code(code, "check code")
    choice(kind, CHECK_KINDS, "kind")
    choice(result, CHECK_RESULTS, "result")
    checked = parse_datetime(checked_at, "checked_at")
    plot = _plot_record(conn, plot_code)
    _refuse_retired_plot(plot, "checks")
    if performance_id is not None:
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(plot["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} belongs to"
                f" {performance['production_code']}, not {plot['production_code']}",
                code="performance_plot_mismatch",
            )
    with mutate(conn):
        _unique_code(conn, "flying_checks", check_code, "flying check")
        cursor = conn.execute(
            "INSERT INTO flying_checks (code, plot_id, performance_id, kind,"
            " result, checked_at, checked_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check_code,
                plot["id"],
                performance_id,
                kind,
                result,
                format_datetime(checked),
                clean_text(checked_by, "checked_by"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        dropped: list[str] = []
        if result == "fail":
            dropped = _drop_plots_touching(conn, actor, f"{kind} check failed", also=plot)
        audit.record(
            conn,
            actor,
            "flying.check_add",
            "flying_check",
            int(cursor.lastrowid or 0),
            {
                "code": check_code,
                "plot": plot["code"],
                "kind": kind,
                "result": result,
                "performance_id": performance_id,
                "plots_unapproved": dropped,
            },
        )
    view = _check_record(conn, check_code)
    view["plots_unapproved"] = dropped
    return view


def list_checks(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    performance_id: int | None = None,
    kind: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """Checks by plot and time, optionally filtered."""
    if kind is not None:
        choice(kind, CHECK_KINDS, "kind")
    if result is not None:
        choice(result, CHECK_RESULTS, "result")
    clauses: list[str] = []
    params: list[Any] = []
    if plot_code is not None:
        clauses.append("k.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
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
        "SELECT k.code FROM flying_checks k" f" {where} ORDER BY k.checked_at, k.id",
        params,
    ).fetchall()
    return [_check_record(conn, str(row["code"])) for row in rows]


def _latest_checks(
    conn: sqlite3.Connection, plot_id: int, performance_id: int
) -> dict[str, dict[str, Any]]:
    """Latest check of each kind for one performance."""
    latest: dict[str, dict[str, Any]] = {}
    rows = conn.execute(
        "SELECT * FROM flying_checks WHERE plot_id = ? AND performance_id = ?"
        " ORDER BY checked_at, id",
        (plot_id, performance_id),
    ).fetchall()
    for row in rows:
        latest[str(row["kind"])] = dict(row)
    return latest


# ------------------------------------------------------------------ flights


def _load_path_hardware_ids(conn: sqlite3.Connection, plot_id: int) -> dict[int, int]:
    """Hardware id -> cue appearances across a plot's load paths.

    Harnesses count once per cue their performer flies; rigged
    components count once per cue they are rigged into.
    """
    counts: dict[int, int] = {}
    rows = conn.execute(
        "SELECT f.harness_id AS hardware_id, COUNT(*) AS n FROM flying_cues c"
        " JOIN flying_performers f ON f.id = c.performer_id"
        " WHERE c.plot_id = ? GROUP BY f.harness_id",
        (plot_id,),
    ).fetchall()
    for row in rows:
        counts[int(row["hardware_id"])] = counts.get(int(row["hardware_id"]), 0) + int(row["n"])
    rows = conn.execute(
        "SELECT ch.hardware_id AS hardware_id, COUNT(*) AS n"
        " FROM flying_cue_hardware ch JOIN flying_cues c ON c.id = ch.cue_id"
        " WHERE c.plot_id = ? GROUP BY ch.hardware_id",
        (plot_id,),
    ).fetchall()
    for row in rows:
        counts[int(row["hardware_id"])] = counts.get(int(row["hardware_id"]), 0) + int(row["n"])
    return counts


def record_flights(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plot_code: str,
    performance_id: int,
    flights_count: int = 1,
    operator_fee_cents: int = 0,
    recorded_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record flown cues at one performance of an approved plot.

    Every cue is flown ``flights_count`` times: cycles accumulate
    on each harness and rigged component, and a recording that
    would push any component past its cycle limit is refused
    whole. The operator fee is exact cents.
    """
    actor = require_actor(actor)
    flight_code = clean_code(code, "flight code")
    bounded_int(flights_count, "flights_count", minimum=1, maximum=10_000)
    bounded_cents(operator_fee_cents, "operator_fee_cents", maximum=MAX_VALUE_CENTS)
    recorded = parse_date(recorded_on, "recorded_on")
    plot = _plot_record(conn, plot_code)
    if plot["status"] != "approved":
        raise StateError(
            f"flying plot {plot['code']} is {plot['status']};" " only an approved plot flies",
            code="flying_plot_not_approved",
        )
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(plot["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {plot['production_code']}",
            code="performance_plot_mismatch",
        )
    increments = {
        hardware_id: appearances * flights_count
        for hardware_id, appearances in _load_path_hardware_ids(conn, int(plot["id"])).items()
    }
    with mutate(conn):
        _unique_code(conn, "flying_flights", flight_code, "flying flight")
        clash = conn.execute(
            "SELECT code FROM flying_flights WHERE plot_id = ? AND performance_id = ?",
            (plot["id"], performance_id),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"flights for {plot['code']} at performance"
                f" #{performance_id} already recorded as {clash['code']}",
                code="flying_flight_exists",
            )
        for hardware_id, increment in sorted(increments.items()):
            row = conn.execute(
                "SELECT code, cycles_used, max_cycles FROM flying_hardware WHERE id = ?",
                (hardware_id,),
            ).fetchone()
            if int(row["cycles_used"]) + increment > int(row["max_cycles"]):
                raise StateError(
                    f"{row['code']} has {int(row['max_cycles']) - int(row['cycles_used'])}"
                    f" cycle(s) left; flying {plot['code']} {flights_count}"
                    f" time(s) needs {increment}",
                    code="flying_cycles_exhausted",
                )
        for hardware_id, increment in sorted(increments.items()):
            conn.execute(
                "UPDATE flying_hardware SET cycles_used = cycles_used + ? WHERE id = ?",
                (increment, hardware_id),
            )
        cursor = conn.execute(
            "INSERT INTO flying_flights (code, plot_id, performance_id,"
            " flights_count, operator_fee_cents, recorded_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                flight_code,
                plot["id"],
                performance_id,
                flights_count,
                operator_fee_cents,
                recorded.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "flying.flights_record",
            "flying_flight",
            int(cursor.lastrowid or 0),
            {
                "code": flight_code,
                "plot": plot["code"],
                "performance_id": performance_id,
                "flights_count": flights_count,
                "operator_fee_cents": operator_fee_cents,
            },
        )
    view = _flight_record(conn, flight_code)
    view["cycles_added"] = {
        str(
            conn.execute(
                "SELECT code FROM flying_hardware WHERE id = ?", (hardware_id,)
            ).fetchone()["code"]
        ): increment
        for hardware_id, increment in sorted(increments.items())
    }
    return view


def list_flights(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    production_code: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Flight records by plot and performance, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if plot_code is not None:
        clauses.append("u.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
    if production_code is not None:
        clauses.append("w.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if performance_id is not None:
        clauses.append("u.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT u.code FROM flying_flights u"
        " JOIN flying_plots w ON w.id = u.plot_id"
        f" {where} ORDER BY u.recorded_on, u.id",
        params,
    ).fetchall()
    return [_flight_record(conn, str(row["code"])) for row in rows]


def flight_report(
    conn: sqlite3.Connection, *, production_code: str | None = None
) -> dict[str, Any]:
    """Flight totals per plot and production, fees exact cents."""
    flights = list_flights(conn, production_code=production_code)
    per_plot: dict[str, dict[str, Any]] = {}
    per_production: dict[str, dict[str, Any]] = {}
    for flight in flights:
        for bucket, key in (
            (per_plot, str(flight["plot_code"])),
            (per_production, str(flight["production_code"])),
        ):
            entry = bucket.setdefault(
                key,
                {
                    "code": key,
                    "performances": 0,
                    "flights_count": 0,
                    "operator_fee_cents": 0,
                },
            )
            entry["performances"] += 1
            entry["flights_count"] += int(flight["flights_count"])
            entry["operator_fee_cents"] += int(flight["operator_fee_cents"])
    return {
        "production_code": production_code,
        "plots": [per_plot[key] for key in sorted(per_plot)],
        "productions": [per_production[key] for key in sorted(per_production)],
        "performance_count": len(flights),
        "total_flights": sum(int(flight["flights_count"]) for flight in flights),
        "total_operator_fee_cents": sum(int(flight["operator_fee_cents"]) for flight in flights),
    }


# ---------------------------------------------------------------- incidents


def _insert_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plot: dict[str, Any] | None,
    asset_kind: str | None,
    asset: dict[str, Any] | None,
    reported_by: str,
    severity: str,
    description: str,
    notes: str,
) -> dict[str, Any]:
    """Insert one incident and apply its cascades; inside mutate."""
    cursor = conn.execute(
        "INSERT INTO flying_incidents (code, plot_id, system_id, hardware_id,"
        " reported_by, severity, description, notes)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            int(plot["id"]) if plot is not None else None,
            int(asset["id"]) if asset_kind == "system" and asset is not None else None,
            int(asset["id"]) if asset_kind == "hardware" and asset is not None else None,
            reported_by,
            severity,
            description,
            notes,
        ),
    )
    quarantined = False
    if asset_kind == "hardware" and asset is not None and asset["status"] != "retired":
        conn.execute(
            "UPDATE flying_hardware SET status = 'quarantined' WHERE id = ?",
            (asset["id"],),
        )
        quarantined = True
    dropped = _drop_plots_touching(
        conn,
        actor,
        f"incident {code} ({severity})",
        system_id=int(asset["id"]) if asset_kind == "system" and asset is not None else None,
        hardware_id=(int(asset["id"]) if asset_kind == "hardware" and asset is not None else None),
        also=plot,
    )
    audit.record(
        conn,
        actor,
        "flying.incident_add",
        "flying_incident",
        int(cursor.lastrowid or 0),
        {
            "code": code,
            "severity": severity,
            "plot": plot["code"] if plot is not None else None,
            "asset": asset["code"] if asset is not None else None,
            "quarantined": quarantined,
            "plots_unapproved": dropped,
        },
    )
    view = _incident_record(conn, code)
    view["quarantined"] = quarantined
    view["plots_unapproved"] = dropped
    return view


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plot_code: str | None = None,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    reported_by: str | None = None,
    severity: str,
    description: str,
    notes: str = "",
) -> dict[str, Any]:
    """File an incident against a plot, a system or a component.

    Any incident drops every approved plot it touches; named
    hardware is quarantined at once, whatever the severity --
    a component that has been in an incident does not fly again
    on somebody's say-so.
    """
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, INCIDENT_SEVERITIES, "severity")
    if plot_code is None and asset_code is None:
        raise ValidationError(
            "an incident names a plot, a system or a piece of hardware",
            code="flying_incident_target_required",
        )
    if (asset_kind is None) != (asset_code is None):
        raise ValidationError(
            "asset_kind and asset_code are given together",
            code="flying_incident_target_required",
        )
    plot = _plot_record(conn, plot_code) if plot_code is not None else None
    asset = (
        _asset_record(conn, asset_kind, asset_code)
        if asset_kind is not None and asset_code is not None
        else None
    )
    reporter = clean_text(reported_by, "reported_by") if reported_by is not None else actor
    with mutate(conn):
        _unique_code(conn, "flying_incidents", incident_code, "flying incident")
        view = _insert_incident(
            conn,
            actor,
            code=incident_code,
            plot=plot,
            asset_kind=asset_kind,
            asset=asset,
            reported_by=reporter,
            severity=severity,
            description=clean_text(description, "description", max_length=1000),
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
    return view


def list_incidents(
    conn: sqlite3.Connection,
    *,
    plot_code: str | None = None,
    asset_kind: str | None = None,
    asset_code: str | None = None,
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
    if plot_code is not None:
        clauses.append("i.plot_id = ?")
        params.append(_plot_record(conn, plot_code)["id"])
    if asset_code is not None:
        if asset_kind is None:
            raise ValidationError(
                "asset_kind is required with asset_code",
                code="flying_incident_target_required",
            )
        asset = _asset_record(conn, asset_kind, asset_code)
        clauses.append(f"i.{_ASSET_COLUMNS[asset_kind]} = ?")
        params.append(asset["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("i.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.code FROM flying_incidents i" f" {where} ORDER BY i.id",
        params,
    ).fetchall()
    return [_incident_record(conn, str(row["code"])) for row in rows]


def review_incident(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open incident under review."""
    actor = require_actor(actor)
    incident = _incident_record(conn, code)
    if incident["status"] != "open":
        raise StateError(
            f"flying incident {incident['code']} is {incident['status']}",
            code="flying_incident_not_open",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_incidents SET status = 'under_review' WHERE id = ?",
            (incident["id"],),
        )
        audit.record(
            conn,
            actor,
            "flying.incident_review",
            "flying_incident",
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
    """Resolve an incident; the resolver is not the reporter.

    Resolution alone does not release quarantined hardware:
    that is the separate release gate.
    """
    actor = require_actor(actor)
    resolver = clean_text(resolved_by, "resolved_by") if resolved_by is not None else actor
    incident = _incident_record(conn, code)
    if incident["status"] == "resolved":
        raise StateError(
            f"flying incident {incident['code']} is already resolved", code="no_change"
        )
    if resolver.casefold() == str(incident["reported_by"]).casefold():
        raise StateError(
            f"{resolver} reported {incident['code']}; resolution needs" " a second person",
            code="resolver_is_reporter",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), resolver, incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "flying.incident_resolve",
            "flying_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolved_by": resolver},
        )
    return _incident_record(conn, code)


def _open_incidents_for_plot(
    conn: sqlite3.Connection, plot: dict[str, Any], cues: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Open incidents on the plot or on assets its cues use."""
    system_ids = {int(cue["system_id"]) for cue in cues}
    hardware_ids = set(_load_path_hardware_ids(conn, int(plot["id"])))
    rows = conn.execute(
        "SELECT code, plot_id, system_id, hardware_id, severity, status"
        " FROM flying_incidents WHERE status IN ('open', 'under_review')"
        " ORDER BY id"
    ).fetchall()
    found: list[dict[str, Any]] = []
    for row in rows:
        if (
            (row["plot_id"] is not None and int(row["plot_id"]) == int(plot["id"]))
            or (row["system_id"] is not None and int(row["system_id"]) in system_ids)
            or (row["hardware_id"] is not None and int(row["hardware_id"]) in hardware_ids)
        ):
            found.append(dict(row))
    return found


# -------------------------------------------------------------- maintenance


def add_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    asset_kind: str,
    asset_code: str,
    kind: str,
    scheduled_on: str,
    technician: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule maintenance against one system or component."""
    actor = require_actor(actor)
    job_code = clean_code(code, "maintenance code")
    choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    asset = _asset_record(conn, asset_kind, asset_code)
    if asset["status"] == "retired":
        raise StateError(
            f"flying {asset_kind} {asset['code']} is retired",
            code="flying_asset_retired",
        )
    column = _ASSET_COLUMNS[asset_kind]
    with mutate(conn):
        _unique_code(conn, "flying_maintenance", job_code, "flying maintenance")
        cursor = conn.execute(
            f"INSERT INTO flying_maintenance (code, {column}, kind, scheduled_on,"
            " technician, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                job_code,
                asset["id"],
                kind,
                scheduled.isoformat(),
                clean_text(technician, "technician", allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "flying.maintenance_add",
            "flying_maintenance",
            int(cursor.lastrowid or 0),
            {"code": job_code, "asset": asset["code"], "kind": kind},
        )
    return _maintenance_record(conn, job_code)


def list_maintenance(
    conn: sqlite3.Connection,
    *,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Maintenance jobs by schedule, optionally filtered."""
    if kind is not None:
        choice(kind, MAINTENANCE_KINDS, "kind")
    if status is not None:
        choice(status, MAINTENANCE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if asset_code is not None:
        if asset_kind is None:
            raise ValidationError(
                "asset_kind is required with asset_code",
                code="flying_maintenance_target_required",
            )
        asset = _asset_record(conn, asset_kind, asset_code)
        clauses.append(f"m.{_ASSET_COLUMNS[asset_kind]} = ?")
        params.append(asset["id"])
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("m.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.code FROM flying_maintenance m" f" {where} ORDER BY m.scheduled_on, m.id",
        params,
    ).fetchall()
    return [_maintenance_record(conn, str(row["code"])) for row in rows]


def _job_asset(job: dict[str, Any]) -> tuple[str, int, str]:
    if job["system_id"] is not None:
        return "system", int(job["system_id"]), str(job["system_code"])
    return "hardware", int(job["hardware_id"]), str(job["hardware_code"])


def _release_asset_if_idle(conn: sqlite3.Connection, asset_kind: str, asset_id: int) -> bool:
    """Return a maintenance asset to active when no job remains.

    Quarantine is never cleared here: an asset under quarantine
    stays quarantined however much maintenance completes.
    """
    column = _ASSET_COLUMNS[asset_kind]
    table = _ASSET_TABLES[asset_kind]
    row = conn.execute(f"SELECT status FROM {table} WHERE id = ?", (asset_id,)).fetchone()
    if row is None or row["status"] != "maintenance":
        return False
    remaining = conn.execute(
        f"SELECT COUNT(*) AS n FROM flying_maintenance WHERE {column} = ?"
        " AND status = 'in_progress'",
        (asset_id,),
    ).fetchone()
    if int(remaining["n"]):
        return False
    conn.execute(f"UPDATE {table} SET status = 'active' WHERE id = ?", (asset_id,))
    return True


def start_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Start a scheduled job; repair-class work downs the asset."""
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"flying maintenance {job['code']} is {job['status']}",
            code="flying_maintenance_not_scheduled",
        )
    asset_kind, asset_id, asset_code = _job_asset(job)
    asset = _asset_record(conn, asset_kind, asset_code)
    if asset["status"] == "retired":
        raise StateError(
            f"flying {asset_kind} {asset_code} is retired", code="flying_asset_retired"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE flying_maintenance SET status = 'in_progress' WHERE id = ?",
            (job["id"],),
        )
        downed = False
        dropped: list[str] = []
        if job["kind"] in ASSET_DOWN_KINDS and asset["status"] == "active":
            conn.execute(
                f"UPDATE {_ASSET_TABLES[asset_kind]} SET status = 'maintenance'" " WHERE id = ?",
                (asset_id,),
            )
            downed = True
            dropped = _drop_plots_touching(
                conn,
                actor,
                f"{asset_kind} {asset_code} into maintenance",
                system_id=asset_id if asset_kind == "system" else None,
                hardware_id=asset_id if asset_kind == "hardware" else None,
            )
        audit.record(
            conn,
            actor,
            "flying.maintenance_start",
            "flying_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "asset": asset_code,
                "asset_downed": downed,
                "plots_unapproved": dropped,
            },
        )
    view = _maintenance_record(conn, code)
    view["asset_downed"] = downed
    view["plots_unapproved"] = dropped
    return view


def complete_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    completed_on: str,
    cost_cents: int = 0,
    next_inspection_on: str | None = None,
) -> dict[str, Any]:
    """Complete an in-progress job at an exact cost.

    An inspection may state the next inspection date, which
    becomes the system's due date or the component's expiry.
    The asset returns to active when its last in-progress job
    finishes, unless it is quarantined.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    next_inspection = (
        parse_date(next_inspection_on, "next_inspection_on")
        if next_inspection_on is not None
        else None
    )
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"flying maintenance {job['code']} is {job['status']}",
            code="flying_maintenance_not_in_progress",
        )
    if completed < parse_date(str(job["scheduled_on"])):
        raise ValidationError(
            f"completed_on {completed.isoformat()} predates scheduled_on" f" {job['scheduled_on']}",
            code="flying_maintenance_backdated",
        )
    if next_inspection is not None and job["kind"] != "inspection":
        raise ValidationError(
            "only an inspection states the next inspection date",
            code="flying_next_inspection_kind",
        )
    if next_inspection is not None and next_inspection <= completed:
        raise ValidationError(
            "next_inspection_on must be after completed_on",
            code="flying_inspection_window",
        )
    asset_kind, asset_id, asset_code = _job_asset(job)
    with mutate(conn):
        conn.execute(
            "UPDATE flying_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), cost_cents, job["id"]),
        )
        if next_inspection is not None:
            if asset_kind == "system":
                conn.execute(
                    "UPDATE flying_systems SET inspection_due_on = ? WHERE id = ?",
                    (next_inspection.isoformat(), asset_id),
                )
            else:
                conn.execute(
                    "UPDATE flying_hardware SET inspection_expires_on = ? WHERE id = ?",
                    (next_inspection.isoformat(), asset_id),
                )
        released = _release_asset_if_idle(conn, asset_kind, asset_id)
        audit.record(
            conn,
            actor,
            "flying.maintenance_complete",
            "flying_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "asset": asset_code,
                "cost_cents": cost_cents,
                "asset_released": released,
            },
        )
    view = _maintenance_record(conn, code)
    view["asset_released"] = released
    return view


def cancel_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a scheduled or in-progress job, releasing the asset."""
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] in ("done", "cancelled"):
        raise StateError(
            f"flying maintenance {job['code']} is {job['status']}",
            code="flying_maintenance_closed",
        )
    asset_kind, asset_id, asset_code = _job_asset(job)
    with mutate(conn):
        conn.execute(
            "UPDATE flying_maintenance SET status = 'cancelled' WHERE id = ?",
            (job["id"],),
        )
        released = _release_asset_if_idle(conn, asset_kind, asset_id)
        audit.record(
            conn,
            actor,
            "flying.maintenance_cancel",
            "flying_maintenance",
            int(job["id"]),
            {"code": job["code"], "asset": asset_code, "asset_released": released},
        )
    view = _maintenance_record(conn, code)
    view["asset_released"] = released
    return view


# -------------------------------------------------------------------- hires


def add_hire(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    asset_kind: str,
    asset_code: str,
    hirer: str,
    starts_on: str,
    ends_on: str,
    fee_cents: int = 0,
    deposit_cents: int = 0,
    condition_out: str = "good",
    notes: str = "",
) -> dict[str, Any]:
    """Book a system or component out; overlaps are refused."""
    actor = require_actor(actor)
    hire_code = clean_code(code, "hire code")
    choice(condition_out, HIRE_CONDITIONS, "condition_out")
    starts = parse_date(starts_on, "starts_on")
    ends = parse_date(ends_on, "ends_on")
    if ends < starts:
        raise ValidationError("ends_on must not precede starts_on", code="hire_window")
    bounded_cents(fee_cents, "fee_cents", maximum=MAX_VALUE_CENTS)
    bounded_cents(deposit_cents, "deposit_cents", maximum=MAX_VALUE_CENTS)
    asset = _asset_record(conn, asset_kind, asset_code)
    if asset["status"] != "active":
        raise StateError(
            f"flying {asset_kind} {asset['code']} is {asset['status']}",
            code="flying_asset_not_active",
        )
    column = _ASSET_COLUMNS[asset_kind]
    with mutate(conn):
        _unique_code(conn, "flying_hires", hire_code, "flying hire")
        clash = conn.execute(
            f"SELECT code FROM flying_hires WHERE {column} = ?"
            " AND status IN ('booked', 'out')"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY code",
            (asset["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{asset['code']} is already hired as {clash['code']}" " over those dates",
                code="flying_hire_overlap",
            )
        cursor = conn.execute(
            f"INSERT INTO flying_hires (code, {column}, hirer, starts_on, ends_on,"
            " fee_cents, deposit_cents, condition_out, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hire_code,
                asset["id"],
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
            "flying.hire_add",
            "flying_hire",
            int(cursor.lastrowid or 0),
            {"code": hire_code, "asset": asset["code"], "fee_cents": fee_cents},
        )
    return _hire_record(conn, hire_code)


def list_hires(
    conn: sqlite3.Connection,
    *,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Hires by start date, optionally filtered."""
    if status is not None:
        choice(status, HIRE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if asset_code is not None:
        if asset_kind is None:
            raise ValidationError(
                "asset_kind is required with asset_code",
                code="flying_hire_target_required",
            )
        asset = _asset_record(conn, asset_kind, asset_code)
        clauses.append(f"y.{_ASSET_COLUMNS[asset_kind]} = ?")
        params.append(asset["id"])
    if status is not None:
        clauses.append("y.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT y.code FROM flying_hires y" f" {where} ORDER BY y.starts_on, y.id",
        params,
    ).fetchall()
    return [_hire_record(conn, str(row["code"])) for row in rows]


def hire_out(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a booked hire out of the building."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"flying hire {hire['code']} is {hire['status']}",
            code="flying_hire_not_booked",
        )
    asset_kind = str(hire["asset_kind"])
    asset = _asset_record(conn, asset_kind, str(hire["asset_code"]))
    if asset["status"] != "active":
        raise StateError(
            f"flying {asset_kind} {asset['code']} is {asset['status']}",
            code="flying_asset_not_active",
        )
    with mutate(conn):
        conn.execute("UPDATE flying_hires SET status = 'out' WHERE id = ?", (hire["id"],))
        dropped = _drop_plots_touching(
            conn,
            actor,
            f"{asset_kind} {asset['code']} out on hire {hire['code']}",
            system_id=int(asset["id"]) if asset_kind == "system" else None,
            hardware_id=int(asset["id"]) if asset_kind == "hardware" else None,
        )
        audit.record(
            conn,
            actor,
            "flying.hire_out",
            "flying_hire",
            int(hire["id"]),
            {"code": hire["code"], "asset": asset["code"], "plots_unapproved": dropped},
        )
    view = _hire_record(conn, code)
    view["plots_unapproved"] = dropped
    return view


def _auto_incident_code(conn: sqlite3.Connection, hire_code: str) -> str:
    base = f"INC-{hire_code}"[:32]
    candidate = base
    suffix = 2
    while conn.execute("SELECT id FROM flying_incidents WHERE code = ?", (candidate,)).fetchone():
        candidate = f"{base[:29]}-{suffix}"
        suffix += 1
    return candidate


def hire_return(
    conn: sqlite3.Connection, actor: str, code: str, *, condition_in: str
) -> dict[str, Any]:
    """Return a hire; damage files an incident and downs the asset.

    Damaged hardware is quarantined through the incident
    cascade; a damaged system goes to maintenance. Either way
    approved plots using the asset lose their approval.
    """
    actor = require_actor(actor)
    choice(condition_in, HIRE_CONDITIONS, "condition_in")
    hire = _hire_record(conn, code)
    if hire["status"] != "out":
        raise StateError(
            f"flying hire {hire['code']} is {hire['status']}",
            code="flying_hire_not_out",
        )
    asset_kind = str(hire["asset_kind"])
    asset = _asset_record(conn, asset_kind, str(hire["asset_code"]))
    with mutate(conn):
        conn.execute(
            "UPDATE flying_hires SET status = 'returned', condition_in = ?" " WHERE id = ?",
            (condition_in, hire["id"]),
        )
        incident_code: str | None = None
        dropped: list[str] = []
        if condition_in == "damaged":
            incident_code = _auto_incident_code(conn, str(hire["code"]))
            view = _insert_incident(
                conn,
                actor,
                code=incident_code,
                plot=None,
                asset_kind=asset_kind,
                asset=asset,
                reported_by=actor,
                severity="medium",
                description=(
                    f"{asset['code']} returned damaged from hire"
                    f" {hire['code']} ({hire['hirer']})"
                ),
                notes="",
            )
            dropped = list(view["plots_unapproved"])
            if asset_kind == "system" and asset["status"] == "active":
                conn.execute(
                    "UPDATE flying_systems SET status = 'maintenance' WHERE id = ?",
                    (asset["id"],),
                )
        audit.record(
            conn,
            actor,
            "flying.hire_return",
            "flying_hire",
            int(hire["id"]),
            {
                "code": hire["code"],
                "asset": asset["code"],
                "condition_in": condition_in,
                "incident": incident_code,
                "plots_unapproved": dropped,
            },
        )
    view = _hire_record(conn, code)
    view["incident_code"] = incident_code
    view["plots_unapproved"] = dropped
    return view


def hire_cancel(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a booked hire that never went out."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"flying hire {hire['code']} is {hire['status']}",
            code="flying_hire_not_booked",
        )
    with mutate(conn):
        conn.execute("UPDATE flying_hires SET status = 'cancelled' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "flying.hire_cancel",
            "flying_hire",
            int(hire["id"]),
            {"code": hire["code"], "asset": hire["asset_code"]},
        )
    return _hire_record(conn, code)


# ----------------------------------------------------------------- readiness


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one plot on ``as_of``: blockers and warnings.

    Blockers: the plot retired or still in draft, no current
    certified operator or rigger (or one person in both roles),
    no performers or cues, cue sequences not contiguous from 1,
    a performer withdrawn, inactive, without a current passing
    fit check, or without a full-height sign-off, a harness or
    rigged component not active, inspection-expired or at the
    end of its age or cycle life, a system not active or past
    its inspection date, an asset out on hire that day, a cue
    whose dynamic load times the safety factor exceeds the
    weakest rating in its load path, and open incidents on the
    plot or its assets. Warnings never block: utilisation over
    80% of the weakest rating, peak speed over 80% of a system
    maximum, average speed over 80% of peak, hardware past 80%
    of its age or cycle life, fit checks, certifications or
    inspections running out inside their warning windows.
    Approval enforces exactly this gate.
    """
    day = parse_date(as_of, "as_of")
    plot = _plot_record(conn, code)
    performers = list_performers(conn, plot_code=str(plot["code"]))
    cues = list_cues(conn, plot_code=str(plot["code"]))
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if plot["status"] == "retired":
        blockers.append({"code": "plot_retired", "message": "plot is retired"})
    elif plot["status"] == "draft":
        blockers.append({"code": "plot_not_assessed", "message": "plot has not been risk assessed"})
    blockers.extend(_crew_blockers(conn, plot, day))
    for role, person_id in (
        ("operator", plot["operator_person_id"]),
        ("rigger", plot["rigger_person_id"]),
    ):
        if person_id is None:
            continue
        record = _certification(conn, int(person_id), role)
        if record is not None and _certification_state(record, day) == "current":
            expires = parse_date(str(record["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": f"{role}_certification_expiring",
                        "message": (
                            f"{role} certification expires {record['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
    if not performers:
        blockers.append({"code": "no_performers", "message": "no performers"})
    if not cues:
        blockers.append({"code": "no_cues", "message": "no cues"})
    sequences = [int(cue["sequence"]) for cue in cues]
    if sequences and sequences != list(range(1, len(sequences) + 1)):
        blockers.append(
            {
                "code": "cue_sequence_gap",
                "message": f"cue sequences {sequences} are not contiguous from 1",
            }
        )
    cued_performer_ids = {int(cue["performer_id"]) for cue in cues}
    performer_reports: list[dict[str, Any]] = []
    for performer in performers:
        label = f"performer {performer['person_code']}"
        cued = int(performer["id"]) in cued_performer_ids
        if performer["status"] != "active":
            if cued:
                blockers.append(
                    {
                        "code": "performer_withdrawn",
                        "message": f"{label} is withdrawn but flies cues",
                    }
                )
            performer_reports.append(
                {
                    "person_code": performer["person_code"],
                    "status": performer["status"],
                    "harness_code": performer["harness_code"],
                    "flying_mass_kg_x10": performer["flying_mass_kg_x10"],
                    "progression": performer["progression"],
                    "cue_count": performer["cue_count"],
                }
            )
            continue
        if performer["person_status"] != "active":
            blockers.append({"code": "performer_inactive", "message": f"{label} is inactive"})
        fit_expires = parse_date(str(performer["fit_expires_on"]))
        if performer["fit_result"] != "pass":
            blockers.append(
                {
                    "code": "fit_check_failed",
                    "message": (
                        f"{label}: latest harness fit check"
                        f" {performer['fit_checked_on']} failed"
                    ),
                }
            )
        elif day > fit_expires:
            blockers.append(
                {
                    "code": "fit_check_stale",
                    "message": (
                        f"{label}: harness fit check {performer['fit_checked_on']}"
                        f" is stale after {performer['fit_expires_on']}"
                    ),
                }
            )
        elif (fit_expires - day).days <= FIT_WARNING_DAYS:
            warnings.append(
                {
                    "code": "fit_check_expiring",
                    "message": (
                        f"{label}: harness fit check runs out" f" {performer['fit_expires_on']}"
                    ),
                }
            )
        if cued and performer["progression"] != "full":
            blockers.append(
                {
                    "code": "signoff_incomplete",
                    "message": (
                        f"{label} progression is {performer['progression']};"
                        " a full-height sign-off is required to fly cues"
                    ),
                }
            )
        performer_reports.append(
            {
                "person_code": performer["person_code"],
                "status": performer["status"],
                "harness_code": performer["harness_code"],
                "harness_status": performer["harness_status"],
                "weight_kg_x10": performer["weight_kg_x10"],
                "costume_allowance_kg_x10": performer["costume_allowance_kg_x10"],
                "flying_mass_kg_x10": performer["flying_mass_kg_x10"],
                "fit_checked_on": performer["fit_checked_on"],
                "fit_result": performer["fit_result"],
                "fit_expires_on": performer["fit_expires_on"],
                "progression": performer["progression"],
                "cue_count": performer["cue_count"],
            }
        )
    cue_reports: list[dict[str, Any]] = []
    for cue in cues:
        label = f"cue {cue['sequence']} ({cue['performer_code']} on {cue['system_code']})"
        if not cue["load_ok"]:
            blockers.append(
                {
                    "code": "load_over_weakest_rating",
                    "message": (
                        f"{label}: dynamic load"
                        f" {int(cue['dynamic_load_kg_x10']) / 10:.1f} kg at safety"
                        f" factor {int(plot['safety_factor_x10']) / 10:.1f} needs"
                        f" {int(cue['required_rating_kg_x10']) / 10:.1f} kg;"
                        f" weakest link {cue['weakest_link']} is rated"
                        f" {int(cue['weakest_rating_kg_x10']) / 10:.1f} kg"
                    ),
                }
            )
        elif int(cue["utilisation_bp"]) > LIFE_WARNING_BP:
            warnings.append(
                {
                    "code": "load_near_weakest_rating",
                    "message": (
                        f"{label}: required rating is"
                        f" {int(cue['utilisation_bp']) / 100:.2f}% of weakest link"
                        f" {cue['weakest_link']}"
                    ),
                }
            )
        if int(cue["peak_speed_m_s_x100"]) * 5 > int(cue["system_max_speed_m_s_x100"]) * 4:
            warnings.append(
                {
                    "code": "speed_near_system_max",
                    "message": (
                        f"{label}: peak speed"
                        f" {int(cue['peak_speed_m_s_x100']) / 100:.2f} m/s is over"
                        f" 80% of system maximum"
                        f" {int(cue['system_max_speed_m_s_x100']) / 100:.2f} m/s"
                    ),
                }
            )
        if int(cue["average_speed_m_s_x100"]) * 5 > int(cue["peak_speed_m_s_x100"]) * 4:
            warnings.append(
                {
                    "code": "average_speed_near_peak",
                    "message": (
                        f"{label}: average speed"
                        f" {int(cue['average_speed_m_s_x100']) / 100:.2f} m/s leaves"
                        f" little ramp inside peak"
                        f" {int(cue['peak_speed_m_s_x100']) / 100:.2f} m/s"
                    ),
                }
            )
        cue_reports.append(
            {
                "sequence": cue["sequence"],
                "performer_code": cue["performer_code"],
                "system_code": cue["system_code"],
                "harness_code": cue["harness_code"],
                "travel_m_x10": cue["travel_m_x10"],
                "height_m_x10": cue["height_m_x10"],
                "peak_speed_m_s_x100": cue["peak_speed_m_s_x100"],
                "average_speed_m_s_x100": cue["average_speed_m_s_x100"],
                "flying_mass_kg_x10": cue["flying_mass_kg_x10"],
                "dynamic_load_kg_x10": cue["dynamic_load_kg_x10"],
                "required_rating_kg_x10": cue["required_rating_kg_x10"],
                "weakest_link": cue["weakest_link"],
                "weakest_rating_kg_x10": cue["weakest_rating_kg_x10"],
                "allowable_load_kg_x10": cue["allowable_load_kg_x10"],
                "utilisation_bp": cue["utilisation_bp"],
                "load_ok": cue["load_ok"],
            }
        )
    # Assets: status, inspection, life and hires.
    systems_seen: dict[int, dict[str, Any]] = {}
    for cue in cues:
        systems_seen[int(cue["system_id"])] = cue
    system_reports: list[dict[str, Any]] = []
    for system_id, cue in sorted(
        systems_seen.items(), key=lambda item: str(item[1]["system_code"])
    ):
        system = get_system(conn, str(cue["system_code"]))
        if system["status"] != "active":
            blockers.append(
                {
                    "code": "system_not_active",
                    "message": f"system {system['code']} is {system['status']}",
                }
            )
        due = parse_date(str(system["inspection_due_on"]))
        if day > due:
            blockers.append(
                {
                    "code": "system_inspection_overdue",
                    "message": (
                        f"system {system['code']} inspection was due"
                        f" {system['inspection_due_on']}"
                    ),
                }
            )
        elif (due - day).days <= INSPECTION_WARNING_DAYS:
            warnings.append(
                {
                    "code": "system_inspection_due_soon",
                    "message": (
                        f"system {system['code']} inspection due" f" {system['inspection_due_on']}"
                    ),
                }
            )
        system_reports.append(
            {
                "system_code": system["code"],
                "kind": system["kind"],
                "status": system["status"],
                "rated_capacity_kg_x10": system["rated_capacity_kg_x10"],
                "max_speed_m_s_x100": system["max_speed_m_s_x100"],
                "inspection_due_on": system["inspection_due_on"],
            }
        )
        _ = system_id
    hardware_reports: list[dict[str, Any]] = []
    for hardware_id in sorted(_load_path_hardware_ids(conn, int(plot["id"]))):
        row = conn.execute(
            "SELECT code FROM flying_hardware WHERE id = ?", (hardware_id,)
        ).fetchone()
        hardware = get_hardware(conn, str(row["code"]), as_of=day.isoformat())
        if hardware["status"] != "active":
            blockers.append(
                {
                    "code": "hardware_not_active",
                    "message": (
                        f"{hardware['kind']} {hardware['code']}" f" is {hardware['status']}"
                    ),
                }
            )
        if hardware["age_expired"]:
            blockers.append(
                {
                    "code": "hardware_retired_by_age",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} aged out"
                        f" {hardware['retires_on']}"
                    ),
                }
            )
        if hardware["cycles_exhausted"]:
            blockers.append(
                {
                    "code": "hardware_retired_by_cycles",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} has used"
                        f" {hardware['cycles_used']}/{hardware['max_cycles']} cycles"
                    ),
                }
            )
        if hardware["inspection_expired"]:
            blockers.append(
                {
                    "code": "hardware_inspection_expired",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} inspection"
                        f" expired {hardware['inspection_expires_on']}"
                    ),
                }
            )
        else:
            expires = parse_date(str(hardware["inspection_expires_on"]))
            if (expires - day).days <= INSPECTION_WARNING_DAYS:
                warnings.append(
                    {
                        "code": "hardware_inspection_expiring",
                        "message": (
                            f"{hardware['kind']} {hardware['code']} inspection"
                            f" expires {hardware['inspection_expires_on']}"
                        ),
                    }
                )
        if hardware["life_state"] == "near_limit":
            warnings.append(
                {
                    "code": "hardware_life_near_limit",
                    "message": (
                        f"{hardware['kind']} {hardware['code']} is past 80% of"
                        f" its life (age {int(hardware['age_life_bp']) / 100:.2f}%,"
                        f" cycles {int(hardware['cycle_life_bp']) / 100:.2f}%)"
                    ),
                }
            )
        hardware_reports.append(
            {
                "hardware_code": hardware["code"],
                "kind": hardware["kind"],
                "status": hardware["status"],
                "rated_load_kg_x10": hardware["rated_load_kg_x10"],
                "inspection_expires_on": hardware["inspection_expires_on"],
                "retires_on": hardware["retires_on"],
                "cycles_used": hardware["cycles_used"],
                "max_cycles": hardware["max_cycles"],
                "life_state": hardware["life_state"],
            }
        )
    asset_refs: list[tuple[str, int, str]] = [
        ("system", system_id, str(cue["system_code"])) for system_id, cue in systems_seen.items()
    ] + [
        ("hardware", hardware_id, str(report["hardware_code"]))
        for hardware_id, report in zip(
            sorted(_load_path_hardware_ids(conn, int(plot["id"]))), hardware_reports, strict=False
        )
    ]
    for asset_kind, asset_id, asset_code in asset_refs:
        hire = conn.execute(
            f"SELECT code FROM flying_hires WHERE {_ASSET_COLUMNS[asset_kind]} = ?"
            " AND status = 'out' AND starts_on <= ? AND ends_on >= ? ORDER BY code",
            (asset_id, day.isoformat(), day.isoformat()),
        ).fetchone()
        if hire is not None:
            blockers.append(
                {
                    "code": f"{asset_kind}_on_hire",
                    "message": f"{asset_kind} {asset_code} is out on hire {hire['code']}",
                }
            )
    incidents = _open_incidents_for_plot(conn, plot, cues)
    if incidents:
        named = ", ".join(
            f"{row['code']} ({row['severity']}, {row['status']})" for row in incidents
        )
        blockers.append({"code": "open_incidents", "message": f"open incident(s): {named}"})
    return {
        "plot_code": plot["code"],
        "title": plot["title"],
        "production_code": plot["production_code"],
        "status": plot["status"],
        "as_of": day.isoformat(),
        "operator_code": plot["operator_code"],
        "rigger_code": plot["rigger_code"],
        "safety_factor_x10": plot["safety_factor_x10"],
        "ceiling_height_m_x10": plot["ceiling_height_m_x10"],
        "performers": performer_reports,
        "cues": cue_reports,
        "systems": system_reports,
        "hardware": hardware_reports,
        "peak_dynamic_load_kg_x10": max(
            (int(cue["dynamic_load_kg_x10"]) for cue in cues), default=0
        ),
        "peak_utilisation_bp": max((int(cue["utilisation_bp"]) for cue in cues), default=0),
        "blockers": blockers,
        "warnings": warnings,
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "ready": not blockers,
    }


def performance_readiness(
    conn: sqlite3.Connection, code: str, performance_id: int
) -> dict[str, Any]:
    """Whether one plot may fly at one performance.

    The plot must be approved and still pass the readiness gate
    on the performance date, and the latest check of every one
    of the six kinds for that performance must be a pass. A
    missing kind blocks exactly like a failing one: unchecked
    is not checked.
    """
    plot = _plot_record(conn, code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(plot["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {plot['production_code']}",
            code="performance_plot_mismatch",
        )
    starts = parse_datetime(str(performance["starts_at"]))
    blockers: list[dict[str, str]] = []
    if plot["status"] != "approved":
        blockers.append(
            {
                "code": "plot_not_approved",
                "message": f"plot is {plot['status']}, not approved",
            }
        )
    gate = readiness(conn, str(plot["code"]), as_of=starts.date().isoformat())
    blockers.extend(gate["blockers"])
    latest = _latest_checks(conn, int(plot["id"]), performance_id)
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
        "plot_code": plot["code"],
        "production_code": plot["production_code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "performance_status": performance["status"],
        "plot_status": plot["status"],
        "checks": check_reports,
        "peak_dynamic_load_kg_x10": gate["peak_dynamic_load_kg_x10"],
        "peak_utilisation_bp": gate["peak_utilisation_bp"],
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }


# ------------------------------------------------------------------- reports


def cue_load_report(conn: sqlite3.Connection, *, plot_code: str | None = None) -> dict[str, Any]:
    """The cue load table: every cue's load against its weakest link."""
    cues = list_cues(conn, plot_code=plot_code)
    rows: list[dict[str, Any]] = []
    for cue in cues:
        rows.append(
            {
                "plot_code": cue["plot_code"],
                "sequence": cue["sequence"],
                "description": cue["description"],
                "performer_code": cue["performer_code"],
                "system_code": cue["system_code"],
                "harness_code": cue["harness_code"],
                "flying_mass_kg_x10": cue["flying_mass_kg_x10"],
                "dynamic_factor_bp": cue["dynamic_factor_bp"],
                "dynamic_load_kg_x10": cue["dynamic_load_kg_x10"],
                "safety_factor_x10": cue["safety_factor_x10"],
                "required_rating_kg_x10": cue["required_rating_kg_x10"],
                "weakest_link": cue["weakest_link"],
                "weakest_rating_kg_x10": cue["weakest_rating_kg_x10"],
                "allowable_load_kg_x10": cue["allowable_load_kg_x10"],
                "utilisation_bp": cue["utilisation_bp"],
                "load_ok": cue["load_ok"],
            }
        )
    return {
        "plot_code": plot_code,
        "cues": rows,
        "cue_count": len(rows),
        "overloaded_count": sum(1 for row in rows if not row["load_ok"]),
        "near_limit_count": sum(
            1 for row in rows if row["load_ok"] and int(row["utilisation_bp"]) > LIFE_WARNING_BP
        ),
        "peak_utilisation_bp": max((int(row["utilisation_bp"]) for row in rows), default=0),
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = INSPECTION_WARNING_DAYS,
) -> dict[str, Any]:
    """Inspections overdue or due inside the window, both fleets."""
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=3650)
    attention: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    for system in list_systems(conn):
        if system["status"] == "retired":
            continue
        due = parse_date(str(system["inspection_due_on"]))
        entry = {
            "asset_kind": "system",
            "code": system["code"],
            "kind": system["kind"],
            "status": system["status"],
            "inspection_due_on": system["inspection_due_on"],
            "days_until_due": (due - day).days,
        }
        if due < day:
            attention.append({**entry, "state": "overdue"})
        elif (due - day).days <= within_days:
            due_soon.append({**entry, "state": "due_soon"})
    for hardware in list_hardware(conn, as_of=day.isoformat()):
        if hardware["status"] == "retired":
            continue
        expires = parse_date(str(hardware["inspection_expires_on"]))
        entry = {
            "asset_kind": "hardware",
            "code": hardware["code"],
            "kind": hardware["kind"],
            "status": hardware["status"],
            "inspection_due_on": hardware["inspection_expires_on"],
            "days_until_due": (expires - day).days,
        }
        if expires < day:
            attention.append({**entry, "state": "overdue"})
        elif (expires - day).days <= within_days:
            due_soon.append({**entry, "state": "due_soon"})
    attention.sort(key=lambda item: (str(item["inspection_due_on"]), str(item["code"])))
    due_soon.sort(key=lambda item: (str(item["inspection_due_on"]), str(item["code"])))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "attention": attention,
        "attention_count": len(attention),
        "due_soon": due_soon,
        "due_soon_count": len(due_soon),
    }


def harness_life_report(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Age and cycle life of every harness, worst first."""
    day = parse_date(as_of, "as_of")
    rows: list[dict[str, Any]] = []
    for hardware in list_hardware(conn, kind="harness", as_of=day.isoformat()):
        rows.append(
            {
                "code": hardware["code"],
                "serial": hardware["serial"],
                "size_label": hardware["size_label"],
                "status": hardware["status"],
                "rated_load_kg_x10": hardware["rated_load_kg_x10"],
                "manufactured_on": hardware["manufactured_on"],
                "retires_on": hardware["retires_on"],
                "age_life_bp": hardware["age_life_bp"],
                "cycles_used": hardware["cycles_used"],
                "max_cycles": hardware["max_cycles"],
                "cycles_remaining": hardware["cycles_remaining"],
                "cycle_life_bp": hardware["cycle_life_bp"],
                "inspection_expires_on": hardware["inspection_expires_on"],
                "life_state": hardware["life_state"],
            }
        )
    rows.sort(
        key=lambda item: (
            -max(int(item["age_life_bp"]), int(item["cycle_life_bp"])),
            str(item["code"]),
        )
    )
    return {
        "as_of": day.isoformat(),
        "harnesses": rows,
        "harness_count": len(rows),
        "attention_count": sum(
            1
            for row in rows
            if row["status"] != "retired"
            and row["life_state"] in ("retired_by_age", "retired_by_cycles", "inspection_expired")
        ),
        "near_limit_count": sum(1 for row in rows if row["life_state"] == "near_limit"),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plots, spend, flights, diary risks.

    Fleet value counts the live (non-retired) systems and
    hardware at purchase cost. Maintenance spend is completed
    work only; flight fees are every recorded performance.
    Expiring certifications are current records running out
    inside 30 days; already-expired ones are counted separately.
    Plots not ready are live plots whose readiness gate has
    blockers on ``as_of``. Attention counts what needs a person:
    open critical incidents, overdue inspections, harnesses at
    the end of their life, overdue hire returns, and approved
    plots that no longer pass their gate.
    """
    day = parse_date(as_of, "as_of")
    asset_counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    quarantined_value = 0
    for asset_kind, table in _ASSET_TABLES.items():
        statuses = SYSTEM_STATUSES if asset_kind == "system" else HARDWARE_STATUSES
        counts = {status: 0 for status in statuses}
        for row in conn.execute(f"SELECT status, purchase_cost_cents FROM {table}").fetchall():
            counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "quarantined":
                quarantined_value += int(row["purchase_cost_cents"])
        asset_counts[asset_kind] = counts
    plot_counts = {status: 0 for status in PLOT_STATUSES}
    for row in conn.execute("SELECT status FROM flying_plots").fetchall():
        plot_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM flying_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM flying_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    by_asset_kind = {kind: 0 for kind in ASSET_KINDS}
    for asset_kind in ASSET_KINDS:
        column = _ASSET_COLUMNS[asset_kind]
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM flying_maintenance"
            f" WHERE status = 'done' AND {column} IS NOT NULL"
        ).fetchone()
        by_asset_kind[asset_kind] = int(row["total"])
    flights = flight_report(conn)
    open_by_severity = {severity: 0 for severity in INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM flying_incidents"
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
    inspections = inspection_report(conn, as_of=day.isoformat())
    harness_life = harness_life_report(conn, as_of=day.isoformat())
    loads = cue_load_report(conn)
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
    for plot in list_plots(conn):
        if plot["status"] not in LIVE_PLOT_STATUSES:
            continue
        gate = readiness(conn, str(plot["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "plot_code": plot["code"],
                "status": plot["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if plot["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + inspections["attention_count"]
        + harness_life["attention_count"]
        + len(overdue_hires)
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "asset_counts": asset_counts,
        "fleet_count": sum(
            sum(counts.values()) - counts["retired"] for counts in asset_counts.values()
        ),
        "fleet_value_cents": fleet_value,
        "value_quarantined_cents": quarantined_value,
        "plot_counts": plot_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "maintenance_by_asset_kind_cents": by_asset_kind,
        "flights_count": flights["total_flights"],
        "flight_performances": flights["performance_count"],
        "flight_fee_cents": flights["total_operator_fee_cents"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "inspection_attention": inspections["attention"],
        "inspection_attention_count": inspections["attention_count"],
        "inspection_due_soon_count": inspections["due_soon_count"],
        "harness_attention_count": harness_life["attention_count"],
        "harness_near_limit_count": harness_life["near_limit_count"],
        "overloaded_cue_count": loads["overloaded_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "plots_not_ready": not_ready,
        "plots_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }
