"""Stage water effects: tanks, pumps, rigs, plans and safety gates.

Rain, curtains, fountains, waterfalls and mist are plumbing with an
audience. A water effect that runs is a tank holding enough tested
water, a pump that can feed every rig open at once, a floor that can
carry the standing water the cue sequence leaves on it, drainage
that keeps up, a certified operator, and an approval signed by
somebody else. This module enforces that chain, and keeps the money
exact in integer cents.

House water model (simplified, stated as such)
----------------------------------------------
Volumes are computed in millilitres and rounded half up: a cue at
``flow`` litres per minute for ``duration`` seconds delivers
``flow * duration * 1000 / 60`` millilitres. One litre of water
weighs one kilogram and spread over one square metre is one
millimetre deep, so standing water of ``V`` litres over ``A``
square metres loads the floor at ``V / A`` kilograms per square
metre and stands ``V / A`` millimetres deep -- the two figures are
numerically equal, and both are reported. Stage areas are stored
in tenths of a square metre and floor limits in tenths of a
kilogram per square metre so they stay integer-exact; loads and
depths are reported in hundredths.

A tank keeps a stated reserve: the bottom 5% of capacity
(``RESERVE_BP = 500``) is dead volume that no cue may plan to use.
Usable capacity is capacity minus that reserve; water available to
a plan is the current level minus the reserve, never below zero.

The cue timeline is simulated exactly as written. Cues carry a
start offset and a duration; rigs may overlap, so the inflow at any
moment is the sum of the flows of the cues then running, and the
plan's drainage rate runs against it: over each segment between
cue starts and ends, standing water changes by
``(inflow - drainage) * seconds / 60`` litres, never below zero.
The peak of that simulation -- not the total volume -- is what the
floor must carry. The same sweep per pump gives the peak
simultaneous demand its rigs place on it, which must not exceed
the pump's flow.

Stored-water rules (house figures, stated as such): keep stored
water below 20.0 C or above 60.0 C; 20.0-60.0 C inclusive is the
legionella danger band and blocks readiness. A quality test at or
over 1000 cfu/L fails and blocks; at or over 100 cfu/L it warns.
The latest test per tank governs and must be unexpired (30 days
from testing unless a different validity is recorded). Chemical
dosing concentration assumes the dose weighs 1 g per millilitre:
``ppm = dose_ml * 1000 / tank_litres``; each chemical has a stated
target band and a latest dose outside it warns.

Rules are enforced, not merely recorded:

* **tanks** hold a capacity and a level in litres and walk
  ``active -> maintenance -> active`` under maintenance and hire
  damage, with ``retired`` terminal. Filling past capacity and
  draining (or using) below zero are refused; a maintenance or
  retired tank takes no rigs, no hires and no fills;
* **pumps** state a flow in litres per minute and a pressure in
  tenths of a bar, and are plumbed to one tank. A rig's pump must
  be plumbed to the rig's own tank, and a rig's maximum flow may
  not exceed its pump's flow;
* **operators** are active people certified as ``operator`` or
  ``responsible_person`` for a stated window (expiry strictly
  after certification). Suspension is immediate; an expired or
  suspended certification counts for nothing at assessment,
  approval or readiness. The operator named on a plan must hold an
  active, unexpired ``operator`` record;
* a **plan** belongs to a production, states its stage area, floor
  load limit, drainage rate and refill cost per litre, and walks
  ``draft -> risk_assessed -> approved``, with ``retired`` from any
  live state. Risk assessment requires the certified operator
  above, at least one rig and at least one cue. Approval requires
  the readiness gate below with no blockers, and the approver must
  not be the named operator (separation of duties, compared by
  name). An approved plan is frozen: no new rigs or cues and no
  operator swaps. A failing check, a failing quality test or a
  critical incident drops it back to ``risk_assessed`` at once --
  approval never survives contrary evidence;
* **rigs** (rain, water curtain, fountain, waterfall, mist) belong
  to a plan and are fed by one pump and one tank, all active when
  the rig is added;
* **cues** run on a rig of the plan at or under the rig's maximum
  flow, with unique sequence numbers that must be contiguous from
  1 before approval, start offsets that do not go backwards as the
  sequence advances, and no two cues overlapping on the same rig;
* **checks** are the six pre-show kinds -- floor protection,
  drainage clear, pump test, e-stop, slip test and hose inspection.
  Performance readiness requires the latest check of every kind
  for that performance to pass;
* **usage** is recorded per performance against a tank the plan
  actually uses, only for an approved plan: the litres come out of
  the tank level at once and the refill cost is litres times the
  plan's stated rate, in exact cents;
* **incidents** walk ``open -> under_review -> resolved`` against a
  plan, a tank, a pump or a rig. Open incidents on the plan or on
  assets its rigs use block approval; critical incidents drop
  every approved plan they touch; resolution needs a resolver who
  is not the reporter;
* **maintenance** walks ``scheduled -> in_progress -> done`` with a
  cancelled branch, against one tank, pump or rig. Starting a
  repair, descale, pump service or seal replacement takes an
  active asset into ``maintenance``; finishing (or cancelling) the
  last in-progress job returns it to ``active``. Completed costs
  accumulate per asset and per kind in exact cents; estimates
  never count as spend;
* **hires** book a tank, pump or rig out and back. Overlapping
  live hires of one asset are refused, as are hires of maintenance
  or retired assets. Returning an asset damaged auto-files a
  medium incident in the actor's name and sends the asset to
  maintenance. Fees and deposits total in exact cents; assets out
  past their return date surface in the digest.

Reports cover per-plan readiness (blockers and warnings: demand
over 80% of the water available, floor load or pump demand over
80% of its limit, cfu or temperature nearing their bands,
certification or quality tests running out), per-performance
readiness, the water-quality report, usage per plan and
production, and a digest of fleet value, chemical and maintenance
spend, usage, open incidents, expiring tests and certifications
and hires.
"""

from __future__ import annotations

import sqlite3
from datetime import date, timedelta
from itertools import pairwise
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

ASSET_KINDS = ("tank", "pump", "rig")
ASSET_STATUSES = ("active", "maintenance", "retired")
OPERATOR_ROLES = ("operator", "responsible_person")
OPERATOR_STATUSES = ("active", "suspended", "expired")
PLAN_STATUSES = ("draft", "risk_assessed", "approved", "retired")
LIVE_PLAN_STATUSES = ("draft", "risk_assessed", "approved")
RIG_KINDS = ("rain", "water_curtain", "fountain", "waterfall", "mist")
CHECK_KINDS = (
    "floor_protection",
    "drainage_clear",
    "pump_test",
    "e_stop",
    "slip_test",
    "hose_inspection",
)
CHECK_RESULTS = ("pass", "fail")
CHEMICALS = ("chlorine", "bromine", "biocide", "algaecide", "ph_adjuster", "other")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
MAINTENANCE_KINDS = (
    "repair",
    "inspection",
    "cleaning",
    "descale",
    "pump_service",
    "filter_change",
    "seal_replacement",
)
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
ASSET_DOWN_KINDS = ("repair", "descale", "pump_service", "seal_replacement")
HIRE_STATUSES = ("booked", "out", "returned", "cancelled")
LIVE_HIRE_STATUSES = ("booked", "out")
HIRE_CONDITIONS = ("good", "worn", "damaged")

RESERVE_BP = 500
TEMP_SAFE_BELOW_C_X10 = 200
TEMP_SAFE_ABOVE_C_X10 = 600
TEMP_NEAR_BAND_C_X10 = 180
CFU_WARNING_PER_LITRE = 100
CFU_BLOCKER_PER_LITRE = 1000
QUALITY_INTERVAL_DAYS = 30
QUALITY_WARNING_DAYS = 7
WARNING_WINDOW_DAYS = 30
MAX_VALUE_CENTS = 100_000_000
# Stated target bands in hundredths of a ppm; None means no house band.
CHEMICAL_BANDS_PPM_X100: dict[str, tuple[int, int] | None] = {
    "chlorine": (100, 300),
    "bromine": (200, 400),
    "biocide": (1000, 5000),
    "algaecide": (500, 2000),
    "ph_adjuster": None,
    "other": None,
}

_ASSET_TABLES = {"tank": "water_tanks", "pump": "water_pumps", "rig": "water_rigs"}
_ASSET_COLUMNS = {"tank": "tank_id", "pump": "pump_id", "rig": "rig_id"}


# ------------------------------------------------------------------- model


def _round_half_up(numerator: int, denominator: int) -> int:
    """Integer division rounding half up, sign-aware."""
    if numerator >= 0:
        return (numerator + denominator // 2) // denominator
    return -((-numerator + denominator // 2) // denominator)


def cue_volume_ml(flow_l_min: int, duration_seconds: int) -> int:
    """Millilitres a cue delivers: flow * duration / 60 litres."""
    bounded_int(flow_l_min, "flow_l_min", minimum=0, maximum=100_000_000)
    bounded_int(duration_seconds, "duration_seconds", minimum=0, maximum=100_000_000)
    return _round_half_up(flow_l_min * duration_seconds * 1000, 60)


def reserve_litres(capacity_litres: int) -> int:
    """Dead volume at the bottom of a tank: the stated 5% reserve."""
    bounded_int(capacity_litres, "capacity_litres", minimum=0, maximum=100_000_000)
    return capacity_litres * RESERVE_BP // 10_000


def usable_capacity_litres(capacity_litres: int) -> int:
    """Capacity a cue sequence may plan to use, reserve excluded."""
    return capacity_litres - reserve_litres(capacity_litres)


def available_litres(level_litres: int, capacity_litres: int) -> int:
    """Water a plan may draw now: level above the reserve, floored."""
    bounded_int(level_litres, "level_litres", minimum=0, maximum=100_000_000)
    return max(0, level_litres - reserve_litres(capacity_litres))


def floor_load_kg_m2_x100(standing_ml: int, stage_area_m2_x10: int) -> int:
    """Floor load in hundredths of a kg/m2; 1 litre weighs 1 kg."""
    bounded_int(standing_ml, "standing_ml", minimum=0, maximum=10_000_000_000)
    bounded_int(stage_area_m2_x10, "stage_area_m2_x10", minimum=1, maximum=100_000_000)
    return _round_half_up(standing_ml, stage_area_m2_x10)


def depth_mm_x100(standing_ml: int, stage_area_m2_x10: int) -> int:
    """Standing depth in hundredths of a millimetre.

    One litre over one square metre is one millimetre deep, so
    this is numerically the floor load figure; both are reported
    because the floor cares about one and ankles about the other.
    """
    return floor_load_kg_m2_x100(standing_ml, stage_area_m2_x10)


def concentration_ppm_x100(dose_ml: int, tank_volume_litres: int) -> int:
    """Dosing concentration in hundredths of a ppm.

    The dose is taken to weigh 1 g per millilitre, so its mass in
    milligrams over the tank volume in litres is ppm.
    """
    bounded_int(dose_ml, "dose_ml", minimum=0, maximum=100_000_000)
    bounded_int(tank_volume_litres, "tank_volume_litres", minimum=1, maximum=100_000_000)
    return _round_half_up(dose_ml * 100_000, tank_volume_litres)


def temperature_state(temperature_c_x10: int) -> str:
    """``cold`` below 20.0 C, ``hot`` above 60.0 C, else ``danger``."""
    bounded_int(temperature_c_x10, "temperature_c_x10", minimum=-1000, maximum=2000)
    if temperature_c_x10 < TEMP_SAFE_BELOW_C_X10:
        return "cold"
    if temperature_c_x10 > TEMP_SAFE_ABOVE_C_X10:
        return "hot"
    return "danger"


def cfu_state(cfu_per_litre: int) -> str:
    """``ok`` under 100, ``warning`` under 1000, else ``failing``."""
    bounded_int(cfu_per_litre, "cfu_per_litre", minimum=0, maximum=100_000_000)
    if cfu_per_litre >= CFU_BLOCKER_PER_LITRE:
        return "failing"
    if cfu_per_litre >= CFU_WARNING_PER_LITRE:
        return "warning"
    return "ok"


def simulate_timeline(cues: list[dict[str, Any]], drainage_l_min: int) -> dict[str, Any]:
    """Simulate standing water over a cue timeline, segment by segment.

    Each cue needs ``flow_l_min``, ``start_offset_seconds`` and
    ``duration_seconds``. Inflow is the sum of the flows then
    running; drainage runs against it; standing water never goes
    below zero. Returns the segment trace, the peak standing
    volume and when it is reached, the final standing volume, and
    the total inflow and drained volumes, all in millilitres.
    """
    bounded_int(drainage_l_min, "drainage_l_min", minimum=0, maximum=100_000_000)
    marks = sorted(
        {int(cue["start_offset_seconds"]) for cue in cues}
        | {int(cue["start_offset_seconds"]) + int(cue["duration_seconds"]) for cue in cues}
    )
    segments: list[dict[str, Any]] = []
    standing_ml = 0
    peak_ml = 0
    peak_at_seconds = 0
    total_inflow_ml = 0
    for start, end in pairwise(marks):
        inflow = sum(
            int(cue["flow_l_min"])
            for cue in cues
            if int(cue["start_offset_seconds"])
            <= start
            < int(cue["start_offset_seconds"]) + int(cue["duration_seconds"])
        )
        seconds = end - start
        total_inflow_ml += cue_volume_ml(inflow, seconds)
        delta_ml = _round_half_up((inflow - drainage_l_min) * seconds * 1000, 60)
        standing_ml = max(0, standing_ml + delta_ml)
        if standing_ml > peak_ml:
            peak_ml = standing_ml
            peak_at_seconds = end
        segments.append(
            {
                "start_seconds": start,
                "end_seconds": end,
                "inflow_l_min": inflow,
                "drainage_l_min": drainage_l_min,
                "standing_ml_after": standing_ml,
            }
        )
    return {
        "segments": segments,
        "peak_standing_ml": peak_ml,
        "peak_at_seconds": peak_at_seconds,
        "final_standing_ml": standing_ml,
        "total_inflow_ml": total_inflow_ml,
        "drained_ml": total_inflow_ml - standing_ml,
        "drainage_l_min": drainage_l_min,
    }


def _peak_simultaneous_flow(cues: list[dict[str, Any]]) -> int:
    """Peak summed flow of overlapping cues, litres per minute."""
    marks = sorted(
        {int(cue["start_offset_seconds"]) for cue in cues}
        | {int(cue["start_offset_seconds"]) + int(cue["duration_seconds"]) for cue in cues}
    )
    peak = 0
    for start in marks:
        running = sum(
            int(cue["flow_l_min"])
            for cue in cues
            if int(cue["start_offset_seconds"])
            <= start
            < int(cue["start_offset_seconds"]) + int(cue["duration_seconds"])
        )
        peak = max(peak, running)
    return peak


# ---------------------------------------------------------------- fetchers


def _tank_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT * FROM water_tanks WHERE code = ?",
        (clean_code(code, "tank code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water tank {code} not found", code="water_tank_not_found")
    return dict(row)


def _pump_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, t.code AS tank_code, t.status AS tank_status"
        " FROM water_pumps p JOIN water_tanks t ON t.id = p.tank_id"
        " WHERE p.code = ?",
        (clean_code(code, "pump code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water pump {code} not found", code="water_pump_not_found")
    return dict(row)


def _operator_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM water_operators o"
        " JOIN people pe ON pe.id = o.person_id WHERE o.code = ?",
        (clean_code(code, "operator code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water operator {code} not found", code="water_operator_not_found")
    return dict(row)


def _plan_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT w.*, pr.code AS production_code, pr.status AS production_status,"
        " op.code AS operator_code, op.name AS operator_name"
        " FROM water_plans w"
        " JOIN productions pr ON pr.id = w.production_id"
        " LEFT JOIN people op ON op.id = w.operator_person_id WHERE w.code = ?",
        (clean_code(code, "plan code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water plan {code} not found", code="water_plan_not_found")
    return dict(row)


def _rig_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT r.*, w.code AS plan_code, w.status AS plan_status,"
        " p.code AS pump_code, p.status AS pump_status,"
        " p.flow_l_min AS pump_flow_l_min,"
        " t.code AS tank_code, t.status AS tank_status"
        " FROM water_rigs r"
        " JOIN water_plans w ON w.id = r.plan_id"
        " JOIN water_pumps p ON p.id = r.pump_id"
        " JOIN water_tanks t ON t.id = r.tank_id WHERE r.code = ?",
        (clean_code(code, "rig code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water rig {code} not found", code="water_rig_not_found")
    return dict(row)


def _cue_record(conn: sqlite3.Connection, cue_id: int) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, w.code AS plan_code, r.code AS rig_code,"
        " r.kind AS rig_kind, r.max_flow_l_min AS rig_max_flow_l_min,"
        " r.status AS rig_status, r.pump_id AS pump_id, r.tank_id AS tank_id"
        " FROM water_cues c"
        " JOIN water_plans w ON w.id = c.plan_id"
        " JOIN water_rigs r ON r.id = c.rig_id WHERE c.id = ?",
        (cue_id,),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water cue #{cue_id} not found", code="water_cue_not_found")
    return _cue_view(dict(row))


def _quality_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT q.*, t.code AS tank_code FROM water_quality_tests q"
        " JOIN water_tanks t ON t.id = q.tank_id WHERE q.code = ?",
        (clean_code(code, "quality test code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"water quality test {code} not found", code="water_quality_test_not_found"
        )
    return _quality_view(dict(row))


def _dosing_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT d.*, t.code AS tank_code FROM water_dosing d"
        " JOIN water_tanks t ON t.id = d.tank_id WHERE d.code = ?",
        (clean_code(code, "dosing code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water dosing {code} not found", code="water_dosing_not_found")
    return _dosing_view(dict(row))


def _check_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, w.code AS plan_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM water_checks k"
        " JOIN water_plans w ON w.id = k.plan_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE k.code = ?",
        (clean_code(code, "check code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water check {code} not found", code="water_check_not_found")
    return dict(row)


def _usage_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT u.*, w.code AS plan_code, t.code AS tank_code,"
        " pf.starts_at AS performance_starts_at, pr.code AS production_code"
        " FROM water_usage u"
        " JOIN water_plans w ON w.id = u.plan_id"
        " JOIN water_tanks t ON t.id = u.tank_id"
        " JOIN performances pf ON pf.id = u.performance_id"
        " JOIN productions pr ON pr.id = pf.production_id WHERE u.code = ?",
        (clean_code(code, "usage code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water usage {code} not found", code="water_usage_not_found")
    return dict(row)


def _asset_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Derive asset_kind/asset_code on a polymorphic row, in place."""
    for kind in ASSET_KINDS:
        if row.get(f"{kind}_id") is not None:
            row["asset_kind"] = kind
            row["asset_code"] = row.get(f"{kind}_code")
            return row
    row["asset_kind"] = None
    row["asset_code"] = None
    return row


_ASSET_JOINS = (
    " LEFT JOIN water_tanks t ON t.id = {alias}.tank_id"
    " LEFT JOIN water_pumps p ON p.id = {alias}.pump_id"
    " LEFT JOIN water_rigs r ON r.id = {alias}.rig_id"
)
_ASSET_SELECT = (
    " t.code AS tank_code, t.status AS tank_status,"
    " p.code AS pump_code, p.status AS pump_status,"
    " r.code AS rig_code, r.status AS rig_status"
)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT i.*, w.code AS plan_code,{_ASSET_SELECT} FROM water_incidents i"
        " LEFT JOIN water_plans w ON w.id = i.plan_id"
        + _ASSET_JOINS.format(alias="i")
        + " WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water incident {code} not found", code="water_incident_not_found")
    return _asset_fields(dict(row))


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT m.*,{_ASSET_SELECT} FROM water_maintenance m"
        + _ASSET_JOINS.format(alias="m")
        + " WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"water maintenance {code} not found", code="water_maintenance_not_found"
        )
    return _asset_fields(dict(row))


def _hire_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT h.*,{_ASSET_SELECT} FROM water_hires h"
        + _ASSET_JOINS.format(alias="h")
        + " WHERE h.code = ?",
        (clean_code(code, "hire code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"water hire {code} not found", code="water_hire_not_found")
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
    if asset_kind == "tank":
        return _tank_record(conn, code)
    if asset_kind == "pump":
        return _pump_record(conn, code)
    return _rig_record(conn, code)


def _refuse_retired_plan(plan: dict[str, Any], what: str) -> None:
    if plan["status"] == "retired":
        raise StateError(
            f"water plan {plan['code']} is retired; no new {what}",
            code="water_plan_retired",
        )


def _refuse_frozen_plan(plan: dict[str, Any], what: str) -> None:
    """Approved plans are frozen; retired plans take nothing new."""
    _refuse_retired_plan(plan, what)
    if plan["status"] == "approved":
        raise StateError(
            f"water plan {plan['code']} is approved and frozen; no new {what}",
            code="water_plan_approved",
        )


def _drop_approved_plan(
    conn: sqlite3.Connection, actor: str, plan: dict[str, Any], reason: str
) -> bool:
    """Drop an approved plan back to risk_assessed; call inside mutate."""
    if plan["status"] != "approved":
        return False
    conn.execute(
        "UPDATE water_plans SET status = 'risk_assessed', approved_by = '' WHERE id = ?",
        (plan["id"],),
    )
    audit.record(
        conn,
        actor,
        "waterfx.plan_unapproved",
        "water_plan",
        int(plan["id"]),
        {"code": plan["code"], "reason": reason, "was_approved_by": plan["approved_by"]},
    )
    return True


def _plans_using_asset(
    conn: sqlite3.Connection, asset_kind: str, asset_id: int, *, approved_only: bool
) -> list[dict[str, Any]]:
    column = _ASSET_COLUMNS[asset_kind]
    clause = "r.id = ?" if asset_kind == "rig" else f"r.{column} = ?"
    status = " AND w.status = 'approved'" if approved_only else ""
    rows = conn.execute(
        "SELECT DISTINCT w.code FROM water_plans w"
        f" JOIN water_rigs r ON r.plan_id = w.id WHERE {clause}{status}"
        " ORDER BY w.code",
        (asset_id,),
    ).fetchall()
    return [_plan_record(conn, str(row["code"])) for row in rows]


def _drop_plans_for_asset(
    conn: sqlite3.Connection,
    actor: str,
    asset_kind: str,
    asset_id: int,
    reason: str,
    *,
    also: dict[str, Any] | None = None,
) -> list[str]:
    """Drop approved plans an asset (and optionally one plan) touches."""
    candidates = _plans_using_asset(conn, asset_kind, asset_id, approved_only=True)
    if also is not None and all(int(also["id"]) != int(other["id"]) for other in candidates):
        candidates.append(also)
    dropped: list[str] = []
    for candidate in candidates:
        if _drop_approved_plan(conn, actor, candidate, reason):
            dropped.append(str(candidate["code"]))
    return dropped


_EXISTS_CODES = {
    "water_tanks": "water_tank_exists",
    "water_pumps": "water_pump_exists",
    "water_operators": "water_operator_exists",
    "water_plans": "water_plan_exists",
    "water_rigs": "water_rig_exists",
    "water_quality_tests": "water_quality_test_exists",
    "water_dosing": "water_dosing_exists",
    "water_checks": "water_check_exists",
    "water_usage": "water_usage_exists",
    "water_incidents": "water_incident_exists",
    "water_maintenance": "water_maintenance_exists",
    "water_hires": "water_hire_exists",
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
        f" FROM water_maintenance WHERE {column} = ? AND status = 'done'"
        " GROUP BY kind",
        (asset_id,),
    ).fetchall()
    for row in rows:
        by_kind[str(row["kind"])] = int(row["total"])
    return sum(by_kind.values()), by_kind


def _open_incident_count(conn: sqlite3.Connection, asset_kind: str, asset_id: int) -> int:
    column = _ASSET_COLUMNS[asset_kind]
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM water_incidents WHERE {column} = ?"
        " AND status IN ('open', 'under_review')",
        (asset_id,),
    ).fetchone()
    return int(row["n"])


# -------------------------------------------------------------------- tanks


def _latest_quality_test(conn: sqlite3.Connection, tank_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT q.*, t.code AS tank_code FROM water_quality_tests q"
        " JOIN water_tanks t ON t.id = q.tank_id WHERE q.tank_id = ?"
        " ORDER BY q.tested_on DESC, q.id DESC LIMIT 1",
        (tank_id,),
    ).fetchone()
    return _quality_view(dict(row)) if row is not None else None


def _tank_view(conn: sqlite3.Connection, tank: dict[str, Any]) -> dict[str, Any]:
    view = dict(tank)
    capacity = int(view["capacity_litres"])
    level = int(view["level_litres"])
    view["reserve_litres"] = reserve_litres(capacity)
    view["usable_capacity_litres"] = usable_capacity_litres(capacity)
    view["available_litres"] = available_litres(level, capacity)
    view["level_bp"] = level * 10_000 // capacity if capacity else 0
    total, by_kind = _maintenance_totals(conn, "tank", int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "tank", int(view["id"]))
    row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM water_dosing" " WHERE tank_id = ?",
        (view["id"],),
    ).fetchone()
    view["dosing_cost_cents"] = int(row["total"])
    latest = _latest_quality_test(conn, int(view["id"]))
    view["latest_quality_test_code"] = latest["code"] if latest is not None else None
    view["latest_quality_tested_on"] = latest["tested_on"] if latest is not None else None
    view["latest_quality_expires_on"] = latest["expires_on"] if latest is not None else None
    view["latest_cfu_per_litre"] = latest["cfu_per_litre"] if latest is not None else None
    view["latest_temperature_c_x10"] = latest["temperature_c_x10"] if latest is not None else None
    return view


def add_tank(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    capacity_litres: int,
    level_litres: int = 0,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one tank or reservoir, active, at a stated level."""
    actor = require_actor(actor)
    tank_code = clean_code(code, "tank code")
    bounded_int(capacity_litres, "capacity_litres", minimum=1, maximum=10_000_000)
    bounded_int(level_litres, "level_litres", minimum=0, maximum=10_000_000)
    if level_litres > capacity_litres:
        raise ValidationError(
            f"level_litres {level_litres} exceeds capacity_litres {capacity_litres}",
            code="water_tank_overfill",
        )
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        _unique_code(conn, "water_tanks", tank_code, "water tank")
        cursor = conn.execute(
            "INSERT INTO water_tanks (code, name, capacity_litres, level_litres,"
            " purchase_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                tank_code,
                clean_text(name, "name"),
                capacity_litres,
                level_litres,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.tank_add",
            "water_tank",
            int(cursor.lastrowid or 0),
            {"code": tank_code, "capacity_litres": capacity_litres},
        )
    return get_tank(conn, tank_code)


def get_tank(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One tank with reserve, availability, spend and latest test."""
    return _tank_view(conn, _tank_record(conn, code))


def list_tanks(conn: sqlite3.Connection, *, status: str | None = None) -> list[dict[str, Any]]:
    """Tanks by code, optionally filtered."""
    if status is not None:
        choice(status, ASSET_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM water_tanks {where} ORDER BY code", params).fetchall()
    return [get_tank(conn, str(row["code"])) for row in rows]


def _change_tank_level(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    litres: int,
    *,
    filling: bool,
) -> dict[str, Any]:
    actor = require_actor(actor)
    bounded_int(litres, "litres", minimum=1, maximum=10_000_000)
    tank = _tank_record(conn, code)
    if filling and tank["status"] != "active":
        raise StateError(
            f"water tank {tank['code']} is {tank['status']}; fills need an active tank",
            code="water_tank_not_active",
        )
    if tank["status"] == "retired":
        raise StateError(f"water tank {tank['code']} is retired", code="water_tank_retired")
    level = int(tank["level_litres"])
    capacity = int(tank["capacity_litres"])
    new_level = level + litres if filling else level - litres
    if new_level > capacity:
        raise StateError(
            f"filling {litres} litres would take tank {tank['code']} to"
            f" {new_level} of {capacity} litres",
            code="water_tank_overfill",
        )
    if new_level < 0:
        raise StateError(
            f"draining {litres} litres from tank {tank['code']} holding"
            f" {level} litres would empty it past zero",
            code="water_tank_underflow",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_tanks SET level_litres = ? WHERE id = ?",
            (new_level, tank["id"]),
        )
        audit.record(
            conn,
            actor,
            "waterfx.tank_fill" if filling else "waterfx.tank_drain",
            "water_tank",
            int(tank["id"]),
            {"code": tank["code"], "litres": litres, "level_litres": new_level},
        )
    return get_tank(conn, code)


def fill_tank(conn: sqlite3.Connection, actor: str, code: str, *, litres: int) -> dict[str, Any]:
    """Fill an active tank; overflowing its capacity is refused."""
    return _change_tank_level(conn, actor, code, litres, filling=True)


def drain_tank(conn: sqlite3.Connection, actor: str, code: str, *, litres: int) -> dict[str, Any]:
    """Drain a tank (maintenance tanks may be drained to work on)."""
    return _change_tank_level(conn, actor, code, litres, filling=False)


def _retire_asset(
    conn: sqlite3.Connection, actor: str, asset_kind: str, code: str
) -> dict[str, Any]:
    actor = require_actor(actor)
    asset = _asset_record(conn, asset_kind, code)
    label = f"water {asset_kind}"
    if asset["status"] == "retired":
        raise StateError(f"{label} {asset['code']} is already retired", code="no_change")
    column = _ASSET_COLUMNS[asset_kind]
    out = conn.execute(
        f"SELECT code FROM water_hires WHERE {column} = ? AND status = 'out'" " ORDER BY code",
        (asset["id"],),
    ).fetchone()
    if out is not None:
        raise StateError(
            f"{label} {asset['code']} is out on hire {out['code']}",
            code=f"water_{asset_kind}_on_hire",
        )
    working = conn.execute(
        f"SELECT code FROM water_maintenance WHERE {column} = ?"
        " AND status = 'in_progress' ORDER BY code",
        (asset["id"],),
    ).fetchone()
    if working is not None:
        raise StateError(
            f"{label} {asset['code']} has maintenance {working['code']} in progress",
            code=f"water_{asset_kind}_in_maintenance",
        )
    table = _ASSET_TABLES[asset_kind]
    with mutate(conn):
        conn.execute(f"UPDATE {table} SET status = 'retired' WHERE id = ?", (asset["id"],))
        audit.record(
            conn,
            actor,
            f"waterfx.{asset_kind}_retire",
            f"water_{asset_kind}",
            int(asset["id"]),
            {"code": asset["code"], "from": asset["status"]},
        )
    if asset_kind == "tank":
        return get_tank(conn, code)
    if asset_kind == "pump":
        return get_pump(conn, code)
    return get_rig(conn, code)


def retire_tank(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a tank; retirement is terminal."""
    return _retire_asset(conn, actor, "tank", code)


# -------------------------------------------------------------------- pumps


def _pump_view(conn: sqlite3.Connection, pump: dict[str, Any]) -> dict[str, Any]:
    view = dict(pump)
    total, by_kind = _maintenance_totals(conn, "pump", int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "pump", int(view["id"]))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM water_rigs WHERE pump_id = ?", (view["id"],)
    ).fetchone()
    view["rig_count"] = int(row["n"])
    return view


def add_pump(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    tank_code: str,
    flow_l_min: int,
    pressure_bar_x10: int,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one pump plumbed to a tank, active and ready to rig."""
    actor = require_actor(actor)
    pump_code = clean_code(code, "pump code")
    bounded_int(flow_l_min, "flow_l_min", minimum=1, maximum=100_000)
    bounded_int(pressure_bar_x10, "pressure_bar_x10", minimum=1, maximum=1000)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    tank = _tank_record(conn, tank_code)
    if tank["status"] == "retired":
        raise StateError(
            f"water tank {tank['code']} is retired; no new pumps",
            code="water_tank_retired",
        )
    with mutate(conn):
        _unique_code(conn, "water_pumps", pump_code, "water pump")
        cursor = conn.execute(
            "INSERT INTO water_pumps (code, name, tank_id, flow_l_min,"
            " pressure_bar_x10, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                pump_code,
                clean_text(name, "name"),
                tank["id"],
                flow_l_min,
                pressure_bar_x10,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.pump_add",
            "water_pump",
            int(cursor.lastrowid or 0),
            {"code": pump_code, "tank": tank["code"], "flow_l_min": flow_l_min},
        )
    return get_pump(conn, pump_code)


def get_pump(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One pump with its tank, rig count and maintenance spend."""
    return _pump_view(conn, _pump_record(conn, code))


def list_pumps(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    tank_code: str | None = None,
) -> list[dict[str, Any]]:
    """Pumps by code, optionally filtered."""
    if status is not None:
        choice(status, ASSET_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if tank_code is not None:
        clauses.append("tank_id = ?")
        params.append(_tank_record(conn, tank_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM water_pumps {where} ORDER BY code", params).fetchall()
    return [get_pump(conn, str(row["code"])) for row in rows]


def retire_pump(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a pump; retirement is terminal."""
    return _retire_asset(conn, actor, "pump", code)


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
    """Certify one active person as operator or responsible person."""
    actor = require_actor(actor)
    operator_code = clean_code(code, "operator code")
    choice(role, OPERATOR_ROLES, "role")
    certified = parse_date(certified_on, "certified_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= certified:
        raise ValidationError("expires_on must be after certified_on", code="certification_window")
    person = _active_person(conn, person_code, "operator")
    with mutate(conn):
        _unique_code(conn, "water_operators", operator_code, "water operator")
        clash = conn.execute(
            "SELECT code FROM water_operators WHERE person_id = ? AND role = ?",
            (person["id"], role),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{person['code']} already holds a {role} certification" f" ({clash['code']})",
                code="water_operator_exists",
            )
        cursor = conn.execute(
            "INSERT INTO water_operators (code, person_id, role, certified_on,"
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
            "waterfx.operator_add",
            "water_operator",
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
        " pe.status AS person_status FROM water_operators o"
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
            f"water operator {operator['code']} is already suspended", code="no_change"
        )
    if operator["status"] == "expired":
        raise StateError(
            f"water operator {operator['code']} is expired",
            code="water_operator_expired",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_operators SET status = 'suspended' WHERE id = ?",
            (operator["id"],),
        )
        audit.record(
            conn,
            actor,
            "waterfx.operator_suspend",
            "water_operator",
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
        raise StateError(f"water operator {operator['code']} is already active", code="no_change")
    if parse_date(str(operator["expires_on"])) < day:
        with mutate(conn):
            conn.execute(
                "UPDATE water_operators SET status = 'expired' WHERE id = ?",
                (operator["id"],),
            )
            audit.record(
                conn,
                actor,
                "waterfx.operator_expire",
                "water_operator",
                int(operator["id"]),
                {"code": operator["code"], "as_of": day.isoformat()},
            )
        raise StateError(
            f"water operator {operator['code']} expired {operator['expires_on']};"
            " recertification is a new record",
            code="water_operator_expired",
        )
    with mutate(conn):
        conn.execute("UPDATE water_operators SET status = 'active' WHERE id = ?", (operator["id"],))
        audit.record(
            conn,
            actor,
            "waterfx.operator_reactivate",
            "water_operator",
            int(operator["id"]),
            {"code": operator["code"], "as_of": day.isoformat()},
        )
    return get_operator(conn, code)


def _operator_certification(conn: sqlite3.Connection, person_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT o.*, pe.code AS person_code, pe.name AS person_name,"
        " pe.status AS person_status FROM water_operators o"
        " JOIN people pe ON pe.id = o.person_id"
        " WHERE o.person_id = ? AND o.role = 'operator'",
        (person_id,),
    ).fetchone()
    return dict(row) if row is not None else None


def _operator_blockers(
    conn: sqlite3.Connection, plan: dict[str, Any], as_of: date
) -> list[dict[str, str]]:
    """Why the plan's named operator does not currently count."""
    if plan["operator_person_id"] is None:
        return [{"code": "no_operator", "message": "no certified operator assigned"}]
    record = _operator_certification(conn, int(plan["operator_person_id"]))
    if record is None:
        return [
            {
                "code": "operator_uncertified",
                "message": f"operator {plan['operator_code']} holds no operator" " certification",
            }
        ]
    state = _certification_state(record, as_of)
    if state != "current":
        return [
            {
                "code": f"operator_{state}",
                "message": (
                    f"operator {record['person_code']} certification is {state}"
                    f" (expires {record['expires_on']})"
                ),
            }
        ]
    if record["person_status"] != "active":
        return [
            {
                "code": "operator_inactive",
                "message": f"operator {record['person_code']} is inactive",
            }
        ]
    return []


# -------------------------------------------------------------------- plans


def add_plan(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    stage_area_m2_x10: int = 1000,
    floor_limit_kg_m2_x10: int = 250,
    drainage_l_min: int = 0,
    refill_cost_cents_per_litre: int = 1,
    operator_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Open a water plan in draft for one production."""
    actor = require_actor(actor)
    plan_code = clean_code(code, "plan code")
    bounded_int(stage_area_m2_x10, "stage_area_m2_x10", minimum=1, maximum=1_000_000)
    bounded_int(floor_limit_kg_m2_x10, "floor_limit_kg_m2_x10", minimum=1, maximum=10_000)
    bounded_int(drainage_l_min, "drainage_l_min", minimum=0, maximum=100_000)
    bounded_int(
        refill_cost_cents_per_litre,
        "refill_cost_cents_per_litre",
        minimum=0,
        maximum=10_000,
    )
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    operator_id: int | None = None
    operator_label: str | None = None
    if operator_code is not None:
        operator = _active_person(conn, operator_code, "operator")
        operator_id = int(operator["id"])
        operator_label = str(operator["code"])
    with mutate(conn):
        _unique_code(conn, "water_plans", plan_code, "water plan")
        cursor = conn.execute(
            "INSERT INTO water_plans (code, production_id, title,"
            " operator_person_id, stage_area_m2_x10, floor_limit_kg_m2_x10,"
            " drainage_l_min, refill_cost_cents_per_litre, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan_code,
                production["id"],
                clean_text(title, "title"),
                operator_id,
                stage_area_m2_x10,
                floor_limit_kg_m2_x10,
                drainage_l_min,
                refill_cost_cents_per_litre,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.plan_add",
            "water_plan",
            int(cursor.lastrowid or 0),
            {
                "code": plan_code,
                "production": production["code"],
                "operator": operator_label,
            },
        )
    return get_plan(conn, plan_code)


def get_plan(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One plan with its rigs, cues and simulated water totals."""
    plan = _plan_record(conn, code)
    plan["rigs"] = list_rigs(conn, plan_code=str(plan["code"]))
    plan["cues"] = list_cues(conn, plan_code=str(plan["code"]))
    plan["rig_count"] = len(plan["rigs"])
    plan["cue_count"] = len(plan["cues"])
    simulation = simulate_timeline(plan["cues"], int(plan["drainage_l_min"]))
    plan["total_volume_ml"] = sum(int(cue["volume_ml"]) for cue in plan["cues"])
    plan["peak_standing_ml"] = simulation["peak_standing_ml"]
    plan["peak_at_seconds"] = simulation["peak_at_seconds"]
    plan["final_standing_ml"] = simulation["final_standing_ml"]
    plan["floor_load_kg_m2_x100"] = floor_load_kg_m2_x100(
        int(simulation["peak_standing_ml"]), int(plan["stage_area_m2_x10"])
    )
    plan["depth_mm_x100"] = depth_mm_x100(
        int(simulation["peak_standing_ml"]), int(plan["stage_area_m2_x10"])
    )
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM water_incidents WHERE plan_id = ?"
        " AND status IN ('open', 'under_review')",
        (plan["id"],),
    ).fetchone()
    plan["open_incident_count"] = int(row["n"])
    usage = conn.execute(
        "SELECT COALESCE(SUM(litres_used), 0) AS litres,"
        " COALESCE(SUM(refill_cost_cents), 0) AS cost"
        " FROM water_usage WHERE plan_id = ?",
        (plan["id"],),
    ).fetchone()
    plan["usage_litres"] = int(usage["litres"])
    plan["usage_cost_cents"] = int(usage["cost"])
    return plan


def list_plans(
    conn: sqlite3.Connection,
    *,
    production_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Plans by code, optionally filtered."""
    if status is not None:
        choice(status, PLAN_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if production_code is not None:
        clauses.append("production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM water_plans {where} ORDER BY code", params).fetchall()
    return [get_plan(conn, str(row["code"])) for row in rows]


def set_plan_operator(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    person_code: str,
    *,
    as_of: str | None = None,
) -> dict[str, Any]:
    """Name the plan's certified operator.

    The person must hold an ``operator`` certification record; with
    ``as_of`` it must also be current on that date. Assessment,
    approval and readiness re-check currency on their own dates
    either way. An approved plan's operator cannot be swapped under
    its approval.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of") if as_of is not None else None
    plan = _plan_record(conn, code)
    _refuse_frozen_plan(plan, "operator changes")
    person = _active_person(conn, person_code, "operator")
    record = _operator_certification(conn, int(person["id"]))
    if record is None:
        raise StateError(
            f"{person['code']} holds no operator certification",
            code="operator_uncertified",
        )
    if day is not None:
        state = _certification_state(record, day)
        if state != "current":
            raise StateError(
                f"operator {person['code']} certification is {state} on"
                f" {day.isoformat()} (expires {record['expires_on']})",
                code=f"operator_{state}",
            )
    if plan["operator_person_id"] == person["id"]:
        raise StateError(
            f"{person['code']} is already operator of {plan['code']}", code="no_change"
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_plans SET operator_person_id = ? WHERE id = ?",
            (person["id"], plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "waterfx.plan_operator",
            "water_plan",
            int(plan["id"]),
            {"code": plan["code"], "operator": person["code"], "was": plan["operator_code"]},
        )
    return get_plan(conn, code)


def assess_plan(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Move a draft plan to risk_assessed, prerequisites enforced.

    The named operator must be certified and current on ``as_of``,
    and the plan must have at least one rig and one cue to assess.
    A plan dropped back to ``risk_assessed`` by later evidence is
    already assessed; it goes through approval again.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    plan = _plan_record(conn, code)
    if plan["status"] == "risk_assessed":
        raise StateError(f"water plan {plan['code']} is already risk assessed", code="no_change")
    _refuse_frozen_plan(plan, "assessment")
    blockers = _operator_blockers(conn, plan, day)
    if not list_rigs(conn, plan_code=str(plan["code"])):
        blockers.append({"code": "no_rigs", "message": "no rigs to assess"})
    if not list_cues(conn, plan_code=str(plan["code"])):
        blockers.append({"code": "no_cues", "message": "no cues to assess"})
    if blockers:
        reasons = "; ".join(blocker["message"] for blocker in blockers)
        raise StateError(
            f"water plan {plan['code']} cannot be risk assessed: {reasons}",
            code="water_plan_not_assessable",
        )
    with mutate(conn):
        conn.execute("UPDATE water_plans SET status = 'risk_assessed' WHERE id = ?", (plan["id"],))
        audit.record(
            conn,
            actor,
            "waterfx.plan_assess",
            "water_plan",
            int(plan["id"]),
            {"code": plan["code"], "as_of": day.isoformat(), "operator": plan["operator_code"]},
        )
    return get_plan(conn, code)


def approve_plan(
    conn: sqlite3.Connection,
    actor: str,
    code: str,
    *,
    as_of: str,
    approver: str | None = None,
) -> dict[str, Any]:
    """Approve a risk-assessed plan through the readiness gate.

    The gate is exactly :func:`readiness` on ``as_of``: no
    blockers, or no approval. The approver (the actor unless named
    otherwise) must not be the named operator -- the person who
    runs the water does not sign it off.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    signer = clean_text(approver, "approver") if approver is not None else actor
    plan = _plan_record(conn, code)
    if plan["status"] == "approved":
        raise StateError(f"water plan {plan['code']} is already approved", code="no_change")
    if plan["status"] != "risk_assessed":
        raise StateError(
            f"water plan {plan['code']} is {plan['status']};"
            " only a risk-assessed plan can be approved",
            code="water_plan_not_assessed",
        )
    if (
        plan["operator_name"] is not None
        and signer.casefold() == str(plan["operator_name"]).casefold()
    ):
        raise StateError(
            f"approver {signer} is the operator of {plan['code']};"
            " approval needs a second person",
            code="approver_is_operator",
        )
    report = readiness(conn, str(plan["code"]), as_of=day.isoformat())
    if report["blockers"]:
        reasons = "; ".join(blocker["message"] for blocker in report["blockers"])
        raise StateError(
            f"water plan {plan['code']} is not ready to approve: {reasons}",
            code="water_plan_not_ready",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_plans SET status = 'approved', approved_by = ? WHERE id = ?",
            (signer, plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "waterfx.plan_approve",
            "water_plan",
            int(plan["id"]),
            {"code": plan["code"], "as_of": day.isoformat(), "approved_by": signer},
        )
    return get_plan(conn, code)


def retire_plan(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a plan from any live state; retirement is terminal."""
    actor = require_actor(actor)
    plan = _plan_record(conn, code)
    if plan["status"] == "retired":
        raise StateError(f"water plan {plan['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE water_plans SET status = 'retired', approved_by = '' WHERE id = ?",
            (plan["id"],),
        )
        audit.record(
            conn,
            actor,
            "waterfx.plan_retire",
            "water_plan",
            int(plan["id"]),
            {"code": plan["code"], "from": plan["status"]},
        )
    return get_plan(conn, code)


# --------------------------------------------------------------------- rigs


def _rig_view(conn: sqlite3.Connection, rig: dict[str, Any]) -> dict[str, Any]:
    view = dict(rig)
    total, by_kind = _maintenance_totals(conn, "rig", int(view["id"]))
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "rig", int(view["id"]))
    return view


def add_rig(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_code: str,
    name: str,
    kind: str,
    pump_code: str,
    tank_code: str,
    max_flow_l_min: int,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Add one rig to a draft or risk-assessed plan.

    Tank and pump must be active, the pump must be plumbed to the
    rig's tank, and the rig's maximum flow may not exceed the
    pump's flow -- a rig that can outrun its pump is a planning
    error, not a cue-time surprise.
    """
    actor = require_actor(actor)
    rig_code = clean_code(code, "rig code")
    choice(kind, RIG_KINDS, "kind")
    bounded_int(max_flow_l_min, "max_flow_l_min", minimum=1, maximum=100_000)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    plan = _plan_record(conn, plan_code)
    _refuse_frozen_plan(plan, "rigs")
    pump = _pump_record(conn, pump_code)
    tank = _tank_record(conn, tank_code)
    for asset_kind, asset in (("pump", pump), ("tank", tank)):
        if asset["status"] != "active":
            raise StateError(
                f"water {asset_kind} {asset['code']} is {asset['status']};"
                f" rigs need an active {asset_kind}",
                code=f"water_{asset_kind}_not_active",
            )
    if int(pump["tank_id"]) != int(tank["id"]):
        raise ValidationError(
            f"pump {pump['code']} is plumbed to tank {pump['tank_code']}," f" not {tank['code']}",
            code="pump_tank_mismatch",
        )
    if max_flow_l_min > int(pump["flow_l_min"]):
        raise ValidationError(
            f"max_flow_l_min {max_flow_l_min} exceeds pump {pump['code']}"
            f" flow {pump['flow_l_min']} L/min",
            code="rig_flow_over_pump",
        )
    with mutate(conn):
        _unique_code(conn, "water_rigs", rig_code, "water rig")
        cursor = conn.execute(
            "INSERT INTO water_rigs (code, plan_id, name, kind, pump_id, tank_id,"
            " max_flow_l_min, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                rig_code,
                plan["id"],
                clean_text(name, "name"),
                kind,
                pump["id"],
                tank["id"],
                max_flow_l_min,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.rig_add",
            "water_rig",
            int(cursor.lastrowid or 0),
            {
                "code": rig_code,
                "plan": plan["code"],
                "kind": kind,
                "pump": pump["code"],
                "tank": tank["code"],
            },
        )
    return get_rig(conn, rig_code)


def get_rig(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One rig with plan, pump and tank resolved."""
    return _rig_view(conn, _rig_record(conn, code))


def list_rigs(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    kind: str | None = None,
    status: str | None = None,
    pump_code: str | None = None,
    tank_code: str | None = None,
) -> list[dict[str, Any]]:
    """Rigs by plan and code, optionally filtered."""
    if kind is not None:
        choice(kind, RIG_KINDS, "kind")
    if status is not None:
        choice(status, ASSET_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        clauses.append("r.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
    if kind is not None:
        clauses.append("r.kind = ?")
        params.append(kind)
    if status is not None:
        clauses.append("r.status = ?")
        params.append(status)
    if pump_code is not None:
        clauses.append("r.pump_id = ?")
        params.append(_pump_record(conn, pump_code)["id"])
    if tank_code is not None:
        clauses.append("r.tank_id = ?")
        params.append(_tank_record(conn, tank_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT r.code FROM water_rigs r"
        " JOIN water_plans w ON w.id = r.plan_id"
        f" {where} ORDER BY w.code, r.code",
        params,
    ).fetchall()
    return [get_rig(conn, str(row["code"])) for row in rows]


def retire_rig(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a rig; retirement is terminal."""
    return _retire_asset(conn, actor, "rig", code)


# --------------------------------------------------------------------- cues


def _cue_view(view: dict[str, Any]) -> dict[str, Any]:
    view["volume_ml"] = cue_volume_ml(int(view["flow_l_min"]), int(view["duration_seconds"]))
    view["volume_litres"] = int(view["volume_ml"]) / 1000
    view["end_offset_seconds"] = int(view["start_offset_seconds"]) + int(view["duration_seconds"])
    return view


def add_cue(
    conn: sqlite3.Connection,
    actor: str,
    *,
    plan_code: str,
    rig_code: str,
    sequence: int,
    description: str,
    flow_l_min: int,
    duration_seconds: int,
    start_offset_seconds: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Add one cue to a draft or risk-assessed plan.

    The rig must belong to the plan and be active (as must its
    pump and tank), the flow must sit at or under the rig maximum,
    start offsets must not go backwards as the sequence advances,
    and one rig cannot run two cues at once -- overlapping cues
    belong on different rigs, where the pump gate judges them.
    """
    actor = require_actor(actor)
    bounded_int(sequence, "sequence", minimum=1, maximum=10_000)
    bounded_int(flow_l_min, "flow_l_min", minimum=1, maximum=100_000)
    bounded_int(duration_seconds, "duration_seconds", minimum=1, maximum=86_400)
    bounded_int(start_offset_seconds, "start_offset_seconds", minimum=0, maximum=604_800)
    plan = _plan_record(conn, plan_code)
    _refuse_frozen_plan(plan, "cues")
    rig = _rig_record(conn, rig_code)
    if int(rig["plan_id"]) != int(plan["id"]):
        raise ValidationError(
            f"rig {rig['code']} belongs to plan {rig['plan_code']}, not {plan['code']}",
            code="rig_plan_mismatch",
        )
    for asset_kind, status in (
        ("rig", rig["status"]),
        ("pump", rig["pump_status"]),
        ("tank", rig["tank_status"]),
    ):
        if status != "active":
            raise StateError(
                f"water {asset_kind} for rig {rig['code']} is {status};" " cues need active assets",
                code=f"water_{asset_kind}_not_active",
            )
    if flow_l_min > int(rig["max_flow_l_min"]):
        raise ValidationError(
            f"flow_l_min {flow_l_min} exceeds rig {rig['code']}"
            f" maximum {rig['max_flow_l_min']} L/min",
            code="cue_flow_over_rig_max",
        )
    existing = list_cues(conn, plan_code=str(plan["code"]))
    for other in existing:
        if (
            int(other["sequence"]) < sequence
            and int(other["start_offset_seconds"]) > start_offset_seconds
        ):
            raise ValidationError(
                f"cue {sequence} starts at {start_offset_seconds}s, before"
                f" cue {other['sequence']} at {other['start_offset_seconds']}s",
                code="cue_timeline_order",
            )
        if (
            int(other["sequence"]) > sequence
            and int(other["start_offset_seconds"]) < start_offset_seconds
        ):
            raise ValidationError(
                f"cue {sequence} starts at {start_offset_seconds}s, after"
                f" cue {other['sequence']} at {other['start_offset_seconds']}s",
                code="cue_timeline_order",
            )
        if int(other["rig_id"]) == int(rig["id"]) and (
            int(other["start_offset_seconds"]) < start_offset_seconds + duration_seconds
            and start_offset_seconds < int(other["end_offset_seconds"])
        ):
            raise ConflictError(
                f"rig {rig['code']} already runs cue {other['sequence']}"
                f" from {other['start_offset_seconds']}s to"
                f" {other['end_offset_seconds']}s",
                code="cue_rig_overlap",
            )
    with mutate(conn):
        clash = conn.execute(
            "SELECT id FROM water_cues WHERE plan_id = ? AND sequence = ?",
            (plan["id"], sequence),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"water plan {plan['code']} already has cue sequence {sequence}",
                code="water_cue_exists",
            )
        cursor = conn.execute(
            "INSERT INTO water_cues (plan_id, rig_id, sequence, description,"
            " flow_l_min, duration_seconds, start_offset_seconds, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                plan["id"],
                rig["id"],
                sequence,
                clean_text(description, "description"),
                flow_l_min,
                duration_seconds,
                start_offset_seconds,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.cue_add",
            "water_cue",
            int(cursor.lastrowid or 0),
            {
                "plan": plan["code"],
                "rig": rig["code"],
                "sequence": sequence,
                "flow_l_min": flow_l_min,
                "duration_seconds": duration_seconds,
                "start_offset_seconds": start_offset_seconds,
            },
        )
    return _cue_record(conn, int(cursor.lastrowid or 0))


def list_cues(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    rig_code: str | None = None,
) -> list[dict[str, Any]]:
    """Cues by plan and sequence, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        clauses.append("c.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
    if rig_code is not None:
        clauses.append("c.rig_id = ?")
        params.append(_rig_record(conn, rig_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.*, w.code AS plan_code, r.code AS rig_code,"
        " r.kind AS rig_kind, r.max_flow_l_min AS rig_max_flow_l_min,"
        " r.status AS rig_status, r.pump_id AS pump_id, r.tank_id AS tank_id"
        " FROM water_cues c"
        " JOIN water_plans w ON w.id = c.plan_id"
        f" JOIN water_rigs r ON r.id = c.rig_id {where}"
        " ORDER BY w.code, c.sequence",
        params,
    ).fetchall()
    return [_cue_view(dict(row)) for row in rows]


# ------------------------------------------------------------ quality tests


def _quality_view(view: dict[str, Any]) -> dict[str, Any]:
    view["cfu_state"] = cfu_state(int(view["cfu_per_litre"]))
    view["temperature_state"] = temperature_state(int(view["temperature_c_x10"]))
    view["passed"] = view["cfu_state"] != "failing" and view["temperature_state"] != "danger"
    return view


def add_quality_test(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    tank_code: str,
    tested_on: str,
    tested_by: str,
    cfu_per_litre: int,
    temperature_c_x10: int,
    valid_days: int = QUALITY_INTERVAL_DAYS,
    lab: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Record one legionella / water-quality test against a tank.

    The test expires ``valid_days`` after ``tested_on`` (the house
    interval is 30 days). A failing result -- at or over 1000
    cfu/L, or stored water in the 20.0-60.0 C danger band -- drops
    every approved plan drawing on the tank to ``risk_assessed``
    immediately.
    """
    actor = require_actor(actor)
    test_code = clean_code(code, "quality test code")
    tested = parse_date(tested_on, "tested_on")
    bounded_int(cfu_per_litre, "cfu_per_litre", minimum=0, maximum=10_000_000)
    bounded_int(temperature_c_x10, "temperature_c_x10", minimum=-500, maximum=1500)
    bounded_int(valid_days, "valid_days", minimum=1, maximum=365)
    tank = _tank_record(conn, tank_code)
    if tank["status"] == "retired":
        raise StateError(
            f"water tank {tank['code']} is retired; no new quality tests",
            code="water_tank_retired",
        )
    expires = tested + timedelta(days=valid_days)
    with mutate(conn):
        _unique_code(conn, "water_quality_tests", test_code, "water quality test")
        cursor = conn.execute(
            "INSERT INTO water_quality_tests (code, tank_id, tested_on, expires_on,"
            " tested_by, cfu_per_litre, temperature_c_x10, lab, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                test_code,
                tank["id"],
                tested.isoformat(),
                expires.isoformat(),
                clean_text(tested_by, "tested_by"),
                cfu_per_litre,
                temperature_c_x10,
                clean_text(lab, "lab", max_length=120, allow_empty=True),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.quality_test_add",
            "water_quality_test",
            int(cursor.lastrowid or 0),
            {
                "code": test_code,
                "tank": tank["code"],
                "cfu_per_litre": cfu_per_litre,
                "temperature_c_x10": temperature_c_x10,
                "expires_on": expires.isoformat(),
            },
        )
        made = _quality_record(conn, test_code)
        dropped: list[str] = []
        if not made["passed"]:
            dropped = _drop_plans_for_asset(
                conn, actor, "tank", int(tank["id"]), f"failing quality test {test_code}"
            )
    result = _quality_record(conn, test_code)
    result["dropped_plans"] = dropped
    return result


def list_quality_tests(
    conn: sqlite3.Connection, *, tank_code: str | None = None
) -> list[dict[str, Any]]:
    """Quality tests by tank, date and code, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if tank_code is not None:
        clauses.append("q.tank_id = ?")
        params.append(_tank_record(conn, tank_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT q.*, t.code AS tank_code FROM water_quality_tests q"
        f" JOIN water_tanks t ON t.id = q.tank_id {where}"
        " ORDER BY t.code, q.tested_on, q.id",
        params,
    ).fetchall()
    return [_quality_view(dict(row)) for row in rows]


def quality_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = QUALITY_WARNING_DAYS,
) -> dict[str, Any]:
    """Water-quality state across the live tanks on ``as_of``.

    Retired tanks are excluded. A tank whose latest test is
    missing, expired, failing on cfu or in the temperature danger
    band needs attention; one expiring inside ``within_days`` is
    due soon. Days overdue count from the expiry date.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=365)
    attention: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    rows = conn.execute(
        "SELECT code FROM water_tanks WHERE status <> 'retired' ORDER BY code"
    ).fetchall()
    for row in rows:
        tank = _tank_record(conn, str(row["code"]))
        latest = _latest_quality_test(conn, int(tank["id"]))
        entry: dict[str, Any] = {
            "tank_code": tank["code"],
            "status": tank["status"],
            "latest_test_code": latest["code"] if latest is not None else None,
            "tested_on": latest["tested_on"] if latest is not None else None,
            "expires_on": latest["expires_on"] if latest is not None else None,
            "cfu_per_litre": latest["cfu_per_litre"] if latest is not None else None,
            "temperature_c_x10": (latest["temperature_c_x10"] if latest is not None else None),
            "state": "missing",
            "days_overdue": None,
            "days_until_expiry": None,
        }
        if latest is None:
            attention.append(entry)
            continue
        expires = parse_date(str(latest["expires_on"]))
        if not latest["passed"]:
            entry["state"] = "failing"
            attention.append(entry)
        elif day > expires:
            entry["state"] = "expired"
            entry["days_overdue"] = (day - expires).days
            attention.append(entry)
        elif (expires - day).days <= within_days:
            entry["state"] = "due_soon"
            entry["days_until_expiry"] = (expires - day).days
            due_soon.append(entry)
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "attention": attention,
        "due_soon": due_soon,
        "attention_count": len(attention),
        "due_soon_count": len(due_soon),
    }


# ------------------------------------------------------------------- dosing


def _dosing_view(view: dict[str, Any]) -> dict[str, Any]:
    view["concentration_ppm_x100"] = concentration_ppm_x100(
        int(view["dose_ml"]), int(view["tank_volume_litres"])
    )
    band = CHEMICAL_BANDS_PPM_X100[str(view["chemical"])]
    view["band_low_ppm_x100"] = band[0] if band is not None else None
    view["band_high_ppm_x100"] = band[1] if band is not None else None
    if band is None:
        view["band_state"] = "no_band"
        view["in_band"] = None
    elif int(view["concentration_ppm_x100"]) < band[0]:
        view["band_state"] = "below_band"
        view["in_band"] = False
    elif int(view["concentration_ppm_x100"]) > band[1]:
        view["band_state"] = "above_band"
        view["in_band"] = False
    else:
        view["band_state"] = "in_band"
        view["in_band"] = True
    return view


def _latest_dosing(conn: sqlite3.Connection, tank_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT d.*, t.code AS tank_code FROM water_dosing d"
        " JOIN water_tanks t ON t.id = d.tank_id WHERE d.tank_id = ?"
        " ORDER BY d.dosed_on DESC, d.id DESC LIMIT 1",
        (tank_id,),
    ).fetchone()
    return _dosing_view(dict(row)) if row is not None else None


def add_dosing(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    tank_code: str,
    chemical: str,
    dose_ml: int,
    dosed_on: str,
    dosed_by: str,
    cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Log one chemical dose into a tank at its current level.

    The tank volume is snapshotted from the level at dosing time,
    so the computed concentration stays true after later fills and
    drains. Dosing an empty tank is refused: there is no water to
    treat and no concentration to compute.
    """
    actor = require_actor(actor)
    dosing_code = clean_code(code, "dosing code")
    choice(chemical, CHEMICALS, "chemical")
    bounded_int(dose_ml, "dose_ml", minimum=1, maximum=1_000_000)
    dosed = parse_date(dosed_on, "dosed_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    tank = _tank_record(conn, tank_code)
    if tank["status"] == "retired":
        raise StateError(
            f"water tank {tank['code']} is retired; no new dosing",
            code="water_tank_retired",
        )
    volume = int(tank["level_litres"])
    if volume <= 0:
        raise StateError(
            f"water tank {tank['code']} is empty; nothing to dose",
            code="water_tank_empty",
        )
    with mutate(conn):
        _unique_code(conn, "water_dosing", dosing_code, "water dosing")
        cursor = conn.execute(
            "INSERT INTO water_dosing (code, tank_id, chemical, dose_ml,"
            " tank_volume_litres, dosed_on, dosed_by, cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                dosing_code,
                tank["id"],
                chemical,
                dose_ml,
                volume,
                dosed.isoformat(),
                clean_text(dosed_by, "dosed_by"),
                cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "waterfx.dosing_add",
            "water_dosing",
            int(cursor.lastrowid or 0),
            {
                "code": dosing_code,
                "tank": tank["code"],
                "chemical": chemical,
                "dose_ml": dose_ml,
                "cost_cents": cost_cents,
            },
        )
    return _dosing_record(conn, dosing_code)


def list_dosing(
    conn: sqlite3.Connection,
    *,
    tank_code: str | None = None,
    chemical: str | None = None,
) -> list[dict[str, Any]]:
    """Dosing logs by tank, date and code, optionally filtered."""
    if chemical is not None:
        choice(chemical, CHEMICALS, "chemical")
    clauses: list[str] = []
    params: list[Any] = []
    if tank_code is not None:
        clauses.append("d.tank_id = ?")
        params.append(_tank_record(conn, tank_code)["id"])
    if chemical is not None:
        clauses.append("d.chemical = ?")
        params.append(chemical)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT d.*, t.code AS tank_code FROM water_dosing d"
        f" JOIN water_tanks t ON t.id = d.tank_id {where}"
        " ORDER BY t.code, d.dosed_on, d.id",
        params,
    ).fetchall()
    return [_dosing_view(dict(row)) for row in rows]


# ------------------------------------------------------------------- checks


def add_check(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_code: str,
    kind: str,
    result: str,
    checked_at: str,
    checked_by: str,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one pre-show check; a fail drops an approved plan.

    A check tied to a performance must belong to the plan's own
    production -- checks for another production's curtain prove
    nothing about this plan's floor.
    """
    actor = require_actor(actor)
    check_code = clean_code(code, "check code")
    choice(kind, CHECK_KINDS, "kind")
    choice(result, CHECK_RESULTS, "result")
    checked = parse_datetime(checked_at, "checked_at")
    plan = _plan_record(conn, plan_code)
    _refuse_retired_plan(plan, "checks")
    if performance_id is not None:
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(plan["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} belongs to"
                f" {performance['production_code']}, not {plan['production_code']}",
                code="performance_plan_mismatch",
            )
    with mutate(conn):
        _unique_code(conn, "water_checks", check_code, "water check")
        cursor = conn.execute(
            "INSERT INTO water_checks (code, plan_id, performance_id, kind,"
            " result, checked_at, checked_by, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                check_code,
                plan["id"],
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
            "waterfx.check_add",
            "water_check",
            int(cursor.lastrowid or 0),
            {
                "code": check_code,
                "plan": plan["code"],
                "kind": kind,
                "result": result,
                "performance_id": performance_id,
            },
        )
        dropped = False
        if result == "fail":
            dropped = _drop_approved_plan(conn, actor, plan, f"failing {kind} check {check_code}")
    made = _check_record(conn, check_code)
    made["plan_status"] = _plan_record(conn, str(plan["code"]))["status"]
    made["dropped_approval"] = dropped
    return made


def list_checks(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    performance_id: int | None = None,
    kind: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """Checks by plan, time and code, optionally filtered."""
    if kind is not None:
        choice(kind, CHECK_KINDS, "kind")
    if result is not None:
        choice(result, CHECK_RESULTS, "result")
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        clauses.append("k.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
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
        "SELECT k.*, w.code AS plan_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM water_checks k"
        " JOIN water_plans w ON w.id = k.plan_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        f" LEFT JOIN productions pr ON pr.id = pf.production_id {where}"
        " ORDER BY w.code, k.checked_at, k.id",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def _latest_checks(
    conn: sqlite3.Connection, plan_id: int, performance_id: int
) -> dict[str, dict[str, Any]]:
    """Latest check of each kind for one plan at one performance."""
    latest: dict[str, dict[str, Any]] = {}
    for check in list_checks(conn, performance_id=performance_id):
        if int(check["plan_id"]) == plan_id:
            latest[str(check["kind"])] = check
    return latest


# -------------------------------------------------------------------- usage


def record_usage(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_code: str,
    performance_id: int,
    tank_code: str,
    litres_used: int,
    recorded_on: str,
    notes: str = "",
) -> dict[str, Any]:
    """Record actual water used at one performance, tank cascade.

    Only an approved plan runs water, the performance must belong
    to the plan's production, and the tank must be one the plan's
    rigs draw on. The litres come out of the tank level at once --
    using more than the tank holds is refused -- and the refill
    cost is litres times the plan's stated rate, exact cents. One
    record per plan, performance and tank.
    """
    actor = require_actor(actor)
    usage_code = clean_code(code, "usage code")
    bounded_int(litres_used, "litres_used", minimum=1, maximum=10_000_000)
    recorded = parse_date(recorded_on, "recorded_on")
    plan = _plan_record(conn, plan_code)
    if plan["status"] != "approved":
        raise StateError(
            f"water plan {plan['code']} is {plan['status']};" " usage needs an approved plan",
            code="water_plan_not_approved",
        )
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(plan["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {plan['production_code']}",
            code="performance_plan_mismatch",
        )
    if performance["status"] == "cancelled":
        raise StateError(
            f"performance #{performance_id} is cancelled",
            code="performance_not_live",
        )
    tank = _tank_record(conn, tank_code)
    rig_tanks = {int(rig["tank_id"]) for rig in list_rigs(conn, plan_code=str(plan["code"]))}
    if int(tank["id"]) not in rig_tanks:
        raise ValidationError(
            f"tank {tank['code']} is not used by plan {plan['code']}",
            code="usage_tank_not_in_plan",
        )
    level = int(tank["level_litres"])
    if litres_used > level:
        raise StateError(
            f"usage of {litres_used} litres exceeds tank {tank['code']}" f" level {level} litres",
            code="water_tank_underflow",
        )
    refill_cost = litres_used * int(plan["refill_cost_cents_per_litre"])
    with mutate(conn):
        _unique_code(conn, "water_usage", usage_code, "water usage")
        clash = conn.execute(
            "SELECT code FROM water_usage WHERE plan_id = ?"
            " AND performance_id = ? AND tank_id = ?",
            (plan["id"], performance_id, tank["id"]),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"usage already recorded for plan {plan['code']} at"
                f" performance #{performance_id} from tank {tank['code']}"
                f" ({clash['code']})",
                code="water_usage_exists",
            )
        cursor = conn.execute(
            "INSERT INTO water_usage (code, plan_id, performance_id, tank_id,"
            " litres_used, refill_cost_cents, tank_level_before_litres,"
            " tank_level_after_litres, recorded_on, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                usage_code,
                plan["id"],
                performance_id,
                tank["id"],
                litres_used,
                refill_cost,
                level,
                level - litres_used,
                recorded.isoformat(),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        conn.execute(
            "UPDATE water_tanks SET level_litres = ? WHERE id = ?",
            (level - litres_used, tank["id"]),
        )
        audit.record(
            conn,
            actor,
            "waterfx.usage_record",
            "water_usage",
            int(cursor.lastrowid or 0),
            {
                "code": usage_code,
                "plan": plan["code"],
                "performance_id": performance_id,
                "tank": tank["code"],
                "litres_used": litres_used,
                "refill_cost_cents": refill_cost,
            },
        )
    return _usage_record(conn, usage_code)


def list_usage(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    production_code: str | None = None,
    performance_id: int | None = None,
    tank_code: str | None = None,
) -> list[dict[str, Any]]:
    """Usage records by performance time and code, optionally filtered."""
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        clauses.append("u.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
    if production_code is not None:
        clauses.append("pf.production_id = ?")
        params.append(productions.get_production(conn, production_code)["id"])
    if performance_id is not None:
        clauses.append("u.performance_id = ?")
        params.append(performance_id)
    if tank_code is not None:
        clauses.append("u.tank_id = ?")
        params.append(_tank_record(conn, tank_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT u.*, w.code AS plan_code, t.code AS tank_code,"
        " pf.starts_at AS performance_starts_at, pr.code AS production_code"
        " FROM water_usage u"
        " JOIN water_plans w ON w.id = u.plan_id"
        " JOIN water_tanks t ON t.id = u.tank_id"
        " JOIN performances pf ON pf.id = u.performance_id"
        f" JOIN productions pr ON pr.id = pf.production_id {where}"
        " ORDER BY pf.starts_at, u.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


def usage_report(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    production_code: str | None = None,
) -> dict[str, Any]:
    """Water used and refill cost, per performance, plan, production."""
    rows = list_usage(conn, plan_code=plan_code, production_code=production_code)
    by_plan: dict[str, dict[str, Any]] = {}
    by_production: dict[str, dict[str, Any]] = {}
    for row in rows:
        for bucket, key in (
            (by_plan, str(row["plan_code"])),
            (by_production, str(row["production_code"])),
        ):
            entry = bucket.setdefault(
                key,
                {
                    "code": key,
                    "performances": 0,
                    "litres_used": 0,
                    "refill_cost_cents": 0,
                },
            )
            entry["litres_used"] += int(row["litres_used"])
            entry["refill_cost_cents"] += int(row["refill_cost_cents"])
    for bucket, key_field in ((by_plan, "plan_code"), (by_production, "production_code")):
        seen: dict[str, set[int]] = {}
        for row in rows:
            seen.setdefault(str(row[key_field]), set()).add(int(row["performance_id"]))
        for key, entry in bucket.items():
            entry["performances"] = len(seen.get(key, set()))
    return {
        "plan_code": plan_code.upper() if plan_code is not None else None,
        "production_code": (production_code.upper() if production_code is not None else None),
        "usage": rows,
        "by_plan": [by_plan[key] for key in sorted(by_plan)],
        "by_production": [by_production[key] for key in sorted(by_production)],
        "performance_count": len({int(row["performance_id"]) for row in rows}),
        "total_litres_used": sum(int(row["litres_used"]) for row in rows),
        "total_refill_cost_cents": sum(int(row["refill_cost_cents"]) for row in rows),
    }


# ---------------------------------------------------------------- incidents


def _insert_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_id: int | None,
    asset_kind: str | None,
    asset_id: int | None,
    reported_by: str,
    severity: str,
    description: str,
    notes: str = "",
) -> int:
    """Insert one incident and its audit row; call inside mutate."""
    columns: dict[str, int | None] = {"tank_id": None, "pump_id": None, "rig_id": None}
    if asset_kind is not None and asset_id is not None:
        columns[_ASSET_COLUMNS[asset_kind]] = asset_id
    cursor = conn.execute(
        "INSERT INTO water_incidents (code, plan_id, tank_id, pump_id, rig_id,"
        " reported_by, severity, description, notes)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plan_id,
            columns["tank_id"],
            columns["pump_id"],
            columns["rig_id"],
            reported_by,
            severity,
            description,
            notes,
        ),
    )
    incident_id = int(cursor.lastrowid or 0)
    audit.record(
        conn,
        actor,
        "waterfx.incident_add",
        "water_incident",
        incident_id,
        {"code": code, "severity": severity, "reported_by": reported_by},
    )
    return incident_id


def add_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    reported_by: str,
    severity: str,
    description: str,
    plan_code: str | None = None,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Report one incident against a plan, an asset, or both.

    An incident attached to neither proves nothing and blocks
    nothing, so at least one attachment is required. A critical
    incident drops every approved plan it touches -- its own plan,
    and any approved plan whose rigs use its asset.
    """
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, INCIDENT_SEVERITIES, "severity")
    if (asset_kind is None) != (asset_code is None):
        raise ValidationError(
            "asset_kind and asset_code go together", code="incident_asset_incomplete"
        )
    if plan_code is None and asset_code is None:
        raise ValidationError(
            "an incident needs a plan, an asset, or both", code="incident_unattached"
        )
    plan = _plan_record(conn, plan_code) if plan_code is not None else None
    asset = (
        _asset_record(conn, str(asset_kind), str(asset_code))
        if asset_kind is not None and asset_code is not None
        else None
    )
    with mutate(conn):
        _unique_code(conn, "water_incidents", incident_code, "water incident")
        _insert_incident(
            conn,
            actor,
            code=incident_code,
            plan_id=int(plan["id"]) if plan is not None else None,
            asset_kind=asset_kind,
            asset_id=int(asset["id"]) if asset is not None else None,
            reported_by=clean_text(reported_by, "reported_by"),
            severity=severity,
            description=clean_text(description, "description", max_length=1000),
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
        dropped: list[str] = []
        if severity == "critical":
            if asset is not None and asset_kind is not None:
                dropped = _drop_plans_for_asset(
                    conn,
                    actor,
                    asset_kind,
                    int(asset["id"]),
                    f"critical incident {incident_code}",
                    also=plan,
                )
            elif plan is not None and _drop_approved_plan(
                conn, actor, plan, f"critical incident {incident_code}"
            ):
                dropped = [str(plan["code"])]
    made = _incident_record(conn, incident_code)
    made["dropped_plans"] = dropped
    return made


def list_incidents(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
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
    if plan_code is not None:
        clauses.append("i.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
    if asset_kind is not None or asset_code is not None:
        if asset_kind is None or asset_code is None:
            raise ValidationError(
                "asset_kind and asset_code go together",
                code="incident_asset_incomplete",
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
        f"SELECT i.*, w.code AS plan_code,{_ASSET_SELECT} FROM water_incidents i"
        " LEFT JOIN water_plans w ON w.id = i.plan_id"
        + _ASSET_JOINS.format(alias="i")
        + f" {where} ORDER BY i.code",
        params,
    ).fetchall()
    return [_asset_fields(dict(row)) for row in rows]


def review_incident(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Move an open incident under review."""
    actor = require_actor(actor)
    incident = _incident_record(conn, code)
    if incident["status"] == "under_review":
        raise StateError(
            f"water incident {incident['code']} is already under review", code="no_change"
        )
    if incident["status"] == "resolved":
        raise StateError(
            f"water incident {incident['code']} is resolved",
            code="water_incident_resolved",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_incidents SET status = 'under_review' WHERE id = ?",
            (incident["id"],),
        )
        audit.record(
            conn,
            actor,
            "waterfx.incident_review",
            "water_incident",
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
        raise StateError(f"water incident {incident['code']} is already resolved", code="no_change")
    if resolver.casefold() == str(incident["reported_by"]).casefold():
        raise StateError(
            f"resolver {resolver} reported {incident['code']};" " resolution needs a second person",
            code="resolver_is_reporter",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), resolver, incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "waterfx.incident_resolve",
            "water_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolved_by": resolver},
        )
    return _incident_record(conn, code)


def _open_incidents_for_plan(
    conn: sqlite3.Connection, plan: dict[str, Any], rigs: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Open incidents on the plan or on assets its rigs use."""
    tank_ids = sorted({int(rig["tank_id"]) for rig in rigs}) or [0]
    pump_ids = sorted({int(rig["pump_id"]) for rig in rigs}) or [0]
    rig_ids = sorted({int(rig["id"]) for rig in rigs}) or [0]
    rows = conn.execute(
        "SELECT DISTINCT code, severity, status FROM water_incidents"
        " WHERE status IN ('open', 'under_review') AND (plan_id = ?"
        f" OR tank_id IN ({','.join('?' * len(tank_ids))})"
        f" OR pump_id IN ({','.join('?' * len(pump_ids))})"
        f" OR rig_id IN ({','.join('?' * len(rig_ids))})) ORDER BY code",
        [plan["id"], *tank_ids, *pump_ids, *rig_ids],
    ).fetchall()
    return [dict(row) for row in rows]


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
    cost_cents: int = 0,
    technician: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule maintenance on one tank, pump or rig; cost is estimate."""
    actor = require_actor(actor)
    maintenance_code = clean_code(code, "maintenance code")
    choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    asset = _asset_record(conn, asset_kind, asset_code)
    if asset["status"] == "retired":
        raise StateError(
            f"water {asset_kind} {asset['code']} is retired; no new maintenance",
            code=f"water_{asset_kind}_retired",
        )
    columns: dict[str, int | None] = {"tank_id": None, "pump_id": None, "rig_id": None}
    columns[_ASSET_COLUMNS[asset_kind]] = int(asset["id"])
    with mutate(conn):
        _unique_code(conn, "water_maintenance", maintenance_code, "water maintenance")
        cursor = conn.execute(
            "INSERT INTO water_maintenance (code, tank_id, pump_id, rig_id, kind,"
            " scheduled_on, cost_cents, technician, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                maintenance_code,
                columns["tank_id"],
                columns["pump_id"],
                columns["rig_id"],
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
            "waterfx.maintenance_add",
            "water_maintenance",
            int(cursor.lastrowid or 0),
            {
                "code": maintenance_code,
                "asset_kind": asset_kind,
                "asset": asset["code"],
                "kind": kind,
            },
        )
    return _maintenance_record(conn, maintenance_code)


def list_maintenance(
    conn: sqlite3.Connection,
    *,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Maintenance by schedule and code, optionally filtered."""
    if status is not None:
        choice(status, MAINTENANCE_STATUSES, "status")
    if kind is not None:
        choice(kind, MAINTENANCE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if asset_kind is not None or asset_code is not None:
        if asset_kind is None or asset_code is None:
            raise ValidationError(
                "asset_kind and asset_code go together",
                code="maintenance_asset_incomplete",
            )
        asset = _asset_record(conn, asset_kind, asset_code)
        clauses.append(f"m.{_ASSET_COLUMNS[asset_kind]} = ?")
        params.append(asset["id"])
    if status is not None:
        clauses.append("m.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT m.*,{_ASSET_SELECT} FROM water_maintenance m"
        + _ASSET_JOINS.format(alias="m")
        + f" {where} ORDER BY m.scheduled_on, m.code",
        params,
    ).fetchall()
    return [_asset_fields(dict(row)) for row in rows]


def _job_asset(job: dict[str, Any]) -> tuple[str, int, str]:
    """(asset_kind, asset_id, asset_status) for a maintenance/hire row."""
    kind = str(job["asset_kind"])
    return kind, int(job[_ASSET_COLUMNS[kind]]), str(job[f"{kind}_status"])


def _release_asset_if_idle(conn: sqlite3.Connection, asset_kind: str, asset_id: int) -> bool:
    """Return a maintenance asset to active when no job is running.

    Call inside mutate, after the finishing job has left
    ``in_progress``. A retired asset is never revived.
    """
    table = _ASSET_TABLES[asset_kind]
    column = _ASSET_COLUMNS[asset_kind]
    asset = conn.execute(f"SELECT status FROM {table} WHERE id = ?", (asset_id,)).fetchone()
    if asset is None or asset["status"] != "maintenance":
        return False
    running = conn.execute(
        f"SELECT id FROM water_maintenance WHERE {column} = ?" " AND status = 'in_progress'",
        (asset_id,),
    ).fetchone()
    if running is not None:
        return False
    conn.execute(f"UPDATE {table} SET status = 'active' WHERE id = ?", (asset_id,))
    return True


def start_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Start scheduled maintenance.

    Starting a repair, descale, pump service or seal replacement
    takes an active asset into ``maintenance``: it leaves the rig
    and hire pools until the work finishes. Inspection, cleaning
    and filter changes are bench work that does not change the
    asset's status.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"water maintenance {job['code']} is {job['status']};" " only scheduled work can start",
            code="water_maintenance_not_scheduled",
        )
    asset_kind, asset_id, asset_status = _job_asset(job)
    if asset_status == "retired":
        raise StateError(
            f"water {asset_kind} {job['asset_code']} is retired",
            code=f"water_{asset_kind}_retired",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE water_maintenance SET status = 'in_progress' WHERE id = ?",
            (job["id"],),
        )
        asset_down = False
        if job["kind"] in ASSET_DOWN_KINDS and asset_status == "active":
            conn.execute(
                f"UPDATE {_ASSET_TABLES[asset_kind]} SET status = 'maintenance'" " WHERE id = ?",
                (asset_id,),
            )
            asset_down = True
        audit.record(
            conn,
            actor,
            "waterfx.maintenance_start",
            "water_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "asset_kind": asset_kind,
                "asset": job["asset_code"],
                "asset_down": asset_down,
            },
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
    in-progress job on a maintenance asset finishes, the asset
    returns to ``active``.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"water maintenance {job['code']} is {job['status']};"
            " only in-progress work can complete",
            code="water_maintenance_not_in_progress",
        )
    if completed < parse_date(str(job["scheduled_on"])):
        raise ValidationError(
            f"completed_on {completed.isoformat()} is before scheduled_on"
            f" {job['scheduled_on']}",
            code="maintenance_completed_early",
        )
    asset_kind, asset_id, _status = _job_asset(job)
    final_cost = int(job["cost_cents"]) if cost_cents is None else cost_cents
    with mutate(conn):
        conn.execute(
            "UPDATE water_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), final_cost, job["id"]),
        )
        released = _release_asset_if_idle(conn, asset_kind, asset_id)
        audit.record(
            conn,
            actor,
            "waterfx.maintenance_complete",
            "water_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "asset_kind": asset_kind,
                "asset": job["asset_code"],
                "completed_on": completed.isoformat(),
                "cost_cents": final_cost,
                "asset_released": released,
            },
        )
    return _maintenance_record(conn, code)


def cancel_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel scheduled or in-progress maintenance.

    Cancelling the last in-progress job on a maintenance asset
    returns it to ``active``, exactly as completing would: the
    asset is down because work is running, not as a punishment.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] not in ("scheduled", "in_progress"):
        raise StateError(
            f"water maintenance {job['code']} is {job['status']}" " and cannot be cancelled",
            code="water_maintenance_not_cancellable",
        )
    asset_kind, asset_id, _status = _job_asset(job)
    with mutate(conn):
        conn.execute("UPDATE water_maintenance SET status = 'cancelled' WHERE id = ?", (job["id"],))
        released = _release_asset_if_idle(conn, asset_kind, asset_id)
        audit.record(
            conn,
            actor,
            "waterfx.maintenance_cancel",
            "water_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "asset_kind": asset_kind,
                "asset": job["asset_code"],
                "asset_released": released,
            },
        )
    return _maintenance_record(conn, code)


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
    """Book one tank, pump or rig out for an inclusive date window.

    The asset must be active, and no live (booked or out) hire of
    the same asset may overlap the window -- sharing a boundary
    day is an overlap, because the asset cannot be in two places.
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
    asset = _asset_record(conn, asset_kind, asset_code)
    if asset["status"] != "active":
        raise StateError(
            f"water {asset_kind} {asset['code']} is {asset['status']};"
            " hires need an active asset",
            code=f"water_{asset_kind}_not_active",
        )
    column = _ASSET_COLUMNS[asset_kind]
    columns: dict[str, int | None] = {"tank_id": None, "pump_id": None, "rig_id": None}
    columns[column] = int(asset["id"])
    with mutate(conn):
        _unique_code(conn, "water_hires", hire_code, "water hire")
        clash = conn.execute(
            "SELECT code, starts_on, ends_on FROM water_hires"
            f" WHERE {column} = ? AND status IN ('booked', 'out')"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on, code",
            (asset["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"water {asset_kind} {asset['code']} is already hired"
                f" {clash['starts_on']} to {clash['ends_on']} ({clash['code']})",
                code="water_hire_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO water_hires (code, tank_id, pump_id, rig_id, hirer,"
            " starts_on, ends_on, fee_cents, deposit_cents, condition_out, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hire_code,
                columns["tank_id"],
                columns["pump_id"],
                columns["rig_id"],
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
            "waterfx.hire_add",
            "water_hire",
            int(cursor.lastrowid or 0),
            {
                "code": hire_code,
                "asset_kind": asset_kind,
                "asset": asset["code"],
                "fee_cents": fee_cents,
            },
        )
    return _hire_record(conn, hire_code)


def list_hires(
    conn: sqlite3.Connection,
    *,
    asset_kind: str | None = None,
    asset_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Hires by start date and code, optionally filtered."""
    if status is not None:
        choice(status, HIRE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if asset_kind is not None or asset_code is not None:
        if asset_kind is None or asset_code is None:
            raise ValidationError(
                "asset_kind and asset_code go together", code="hire_asset_incomplete"
            )
        asset = _asset_record(conn, asset_kind, asset_code)
        clauses.append(f"h.{_ASSET_COLUMNS[asset_kind]} = ?")
        params.append(asset["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT h.*,{_ASSET_SELECT} FROM water_hires h"
        + _ASSET_JOINS.format(alias="h")
        + f" {where} ORDER BY h.starts_on, h.code",
        params,
    ).fetchall()
    return [_asset_fields(dict(row)) for row in rows]


def hire_out(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a booked asset out; it must still be active to leave."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"water hire {hire['code']} is {hire['status']};" " only a booked hire can go out",
            code="water_hire_not_booked",
        )
    asset_kind, _asset_id, asset_status = _job_asset(hire)
    if asset_status != "active":
        raise StateError(
            f"water {asset_kind} {hire['asset_code']} is {asset_status};" " it cannot go out",
            code=f"water_{asset_kind}_not_active",
        )
    with mutate(conn):
        conn.execute("UPDATE water_hires SET status = 'out' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "waterfx.hire_out",
            "water_hire",
            int(hire["id"]),
            {"code": hire["code"], "asset_kind": asset_kind, "asset": hire["asset_code"]},
        )
    return _hire_record(conn, code)


def _auto_incident_code(conn: sqlite3.Connection, hire_code: str) -> str:
    base = f"INC-{hire_code}"[:32].rstrip("-_")
    candidate = base
    suffix = 2
    while conn.execute("SELECT id FROM water_incidents WHERE code = ?", (candidate,)).fetchone():
        tail = f"-{suffix}"
        candidate = base[: 32 - len(tail)] + tail
        suffix += 1
    return candidate


def hire_return(
    conn: sqlite3.Connection, actor: str, code: str, *, condition_in: str
) -> dict[str, Any]:
    """Take an asset back from hire, recording its condition.

    A damaged return auto-files a medium incident in the actor's
    name and sends the asset to maintenance: it does not go back
    into the rig or hire pool until somebody has looked at it.
    """
    actor = require_actor(actor)
    choice(condition_in, HIRE_CONDITIONS, "condition_in")
    hire = _hire_record(conn, code)
    if hire["status"] != "out":
        raise StateError(
            f"water hire {hire['code']} is {hire['status']};" " only an out hire can return",
            code="water_hire_not_out",
        )
    asset_kind, asset_id, asset_status = _job_asset(hire)
    with mutate(conn):
        conn.execute(
            "UPDATE water_hires SET status = 'returned', condition_in = ? WHERE id = ?",
            (condition_in, hire["id"]),
        )
        incident_code: str | None = None
        if condition_in == "damaged":
            incident_code = _auto_incident_code(conn, str(hire["code"]))
            _insert_incident(
                conn,
                actor,
                code=incident_code,
                plan_id=None,
                asset_kind=asset_kind,
                asset_id=asset_id,
                reported_by=actor,
                severity="medium",
                description=(
                    f"{asset_kind.capitalize()} {hire['asset_code']} returned"
                    f" damaged from hire {hire['code']} ({hire['hirer']})"
                ),
            )
            if asset_status == "active":
                conn.execute(
                    f"UPDATE {_ASSET_TABLES[asset_kind]} SET status = 'maintenance'"
                    " WHERE id = ?",
                    (asset_id,),
                )
        audit.record(
            conn,
            actor,
            "waterfx.hire_return",
            "water_hire",
            int(hire["id"]),
            {
                "code": hire["code"],
                "asset_kind": asset_kind,
                "asset": hire["asset_code"],
                "condition_in": condition_in,
                "incident": incident_code,
            },
        )
    made = _hire_record(conn, code)
    made["incident_code"] = incident_code
    return made


def hire_cancel(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a booked hire; an asset already out must come back."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"water hire {hire['code']} is {hire['status']};" " only a booked hire can cancel",
            code="water_hire_not_booked",
        )
    with mutate(conn):
        conn.execute("UPDATE water_hires SET status = 'cancelled' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "waterfx.hire_cancel",
            "water_hire",
            int(hire["id"]),
            {"code": hire["code"], "asset_kind": hire["asset_kind"], "asset": hire["asset_code"]},
        )
    return _hire_record(conn, code)


# ------------------------------------------------------------------ reports


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one plan on ``as_of``: blockers and warnings.

    Blockers: the plan retired or still in draft, no current
    certified operator, no rigs or cues, cue sequences not
    contiguous from 1, a rig/pump/tank not active or out on hire
    that day, a cue over its rig maximum, peak simultaneous demand
    over a pump's flow, cumulative cue volume over a tank's usable
    capacity or over the water currently available above its
    reserve, peak standing water loading the floor over its limit,
    a tank with no quality test, an expired latest test, cfu at or
    over 1000/L, stored water in the 20.0-60.0 C danger band, and
    open incidents on the plan or its assets. Warnings never
    block: demand over 80% of the water available, floor load or
    pump demand over 80% of its limit, a cue over 80% of its rig
    maximum, cfu at or over 100/L, temperature nearing the danger
    band, a latest dose outside its chemical band, a tank level
    under 20% of capacity, and certification or quality tests
    running out inside their warning windows. Approval enforces
    exactly this gate.
    """
    day = parse_date(as_of, "as_of")
    plan = _plan_record(conn, code)
    rigs = list_rigs(conn, plan_code=str(plan["code"]))
    cues = list_cues(conn, plan_code=str(plan["code"]))
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if plan["status"] == "retired":
        blockers.append({"code": "plan_retired", "message": "plan is retired"})
    elif plan["status"] == "draft":
        blockers.append({"code": "plan_not_assessed", "message": "plan has not been risk assessed"})
    blockers.extend(_operator_blockers(conn, plan, day))
    if plan["operator_person_id"] is not None:
        record = _operator_certification(conn, int(plan["operator_person_id"]))
        if record is not None and _certification_state(record, day) == "current":
            expires = parse_date(str(record["expires_on"]))
            if (expires - day).days <= WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": "operator_certification_expiring",
                        "message": (
                            f"operator certification expires {record['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
    if not rigs:
        blockers.append({"code": "no_rigs", "message": "no rigs"})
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
    simulation = simulate_timeline(cues, int(plan["drainage_l_min"]))
    peak_ml = int(simulation["peak_standing_ml"])
    load_x100 = floor_load_kg_m2_x100(peak_ml, int(plan["stage_area_m2_x10"]))
    depth_x100 = depth_mm_x100(peak_ml, int(plan["stage_area_m2_x10"]))
    limit_x100 = int(plan["floor_limit_kg_m2_x10"]) * 10
    if load_x100 > limit_x100:
        blockers.append(
            {
                "code": "floor_load_over_limit",
                "message": (
                    f"peak standing water {peak_ml} ml loads the floor at"
                    f" {load_x100 / 100:.2f} kg/m2 over the"
                    f" {limit_x100 / 100:.2f} kg/m2 limit"
                ),
            }
        )
    elif load_x100 * 5 > limit_x100 * 4:
        warnings.append(
            {
                "code": "floor_load_near_limit",
                "message": (
                    f"peak standing water loads the floor at"
                    f" {load_x100 / 100:.2f} kg/m2, over 80% of the"
                    f" {limit_x100 / 100:.2f} kg/m2 limit"
                ),
            }
        )
    cue_reports: list[dict[str, Any]] = []
    cumulative_ml = 0
    for cue in cues:
        cumulative_ml += int(cue["volume_ml"])
        label = f"cue {cue['sequence']} ({cue['rig_code']})"
        if int(cue["flow_l_min"]) > int(cue["rig_max_flow_l_min"]):
            blockers.append(
                {
                    "code": "cue_flow_over_rig_max",
                    "message": (
                        f"{label}: {cue['flow_l_min']} L/min over rig maximum"
                        f" {cue['rig_max_flow_l_min']} L/min"
                    ),
                }
            )
        elif int(cue["flow_l_min"]) * 5 > int(cue["rig_max_flow_l_min"]) * 4:
            warnings.append(
                {
                    "code": "cue_near_rig_max",
                    "message": (
                        f"{label}: {cue['flow_l_min']} L/min is over 80% of rig"
                        f" maximum {cue['rig_max_flow_l_min']} L/min"
                    ),
                }
            )
        cue_reports.append(
            {
                "sequence": cue["sequence"],
                "rig_code": cue["rig_code"],
                "rig_kind": cue["rig_kind"],
                "flow_l_min": cue["flow_l_min"],
                "duration_seconds": cue["duration_seconds"],
                "start_offset_seconds": cue["start_offset_seconds"],
                "end_offset_seconds": cue["end_offset_seconds"],
                "volume_ml": cue["volume_ml"],
                "cumulative_volume_ml": cumulative_ml,
            }
        )
    # Assets: status, hires, per-tank volume and quality, per-pump demand.
    tanks_seen: dict[int, dict[str, Any]] = {}
    pumps_seen: dict[int, dict[str, Any]] = {}
    for rig in rigs:
        for asset_kind, status, asset_code in (
            ("rig", rig["status"], rig["code"]),
            ("pump", rig["pump_status"], rig["pump_code"]),
            ("tank", rig["tank_status"], rig["tank_code"]),
        ):
            if status != "active":
                blocker = {
                    "code": f"{asset_kind}_not_active",
                    "message": f"{asset_kind} {asset_code} is {status}",
                }
                if blocker not in blockers:
                    blockers.append(blocker)
        tanks_seen[int(rig["tank_id"])] = rig
        pumps_seen[int(rig["pump_id"])] = rig
    asset_refs: list[tuple[str, int, str]] = (
        [("rig", int(rig["id"]), str(rig["code"])) for rig in rigs]
        + [("pump", pump_id, str(rig["pump_code"])) for pump_id, rig in pumps_seen.items()]
        + [("tank", tank_id, str(rig["tank_code"])) for tank_id, rig in tanks_seen.items()]
    )
    for asset_kind, asset_id, asset_code in asset_refs:
        hire = conn.execute(
            f"SELECT code FROM water_hires WHERE {_ASSET_COLUMNS[asset_kind]} = ?"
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
    tank_reports: list[dict[str, Any]] = []
    for tank_id, rig in sorted(tanks_seen.items(), key=lambda item: str(item[1]["tank_code"])):
        tank = get_tank(conn, str(rig["tank_code"]))
        demand_ml = sum(int(cue["volume_ml"]) for cue in cues if int(cue["tank_id"]) == tank_id)
        usable_ml = int(tank["usable_capacity_litres"]) * 1000
        available_ml = int(tank["available_litres"]) * 1000
        if demand_ml > usable_ml:
            blockers.append(
                {
                    "code": "cumulative_over_usable_capacity",
                    "message": (
                        f"tank {tank['code']}: cue volume {demand_ml} ml over"
                        f" usable capacity {usable_ml} ml"
                    ),
                }
            )
        if demand_ml > available_ml:
            blockers.append(
                {
                    "code": "insufficient_tank_volume",
                    "message": (
                        f"tank {tank['code']}: cue volume {demand_ml} ml over"
                        f" {available_ml} ml available above the reserve"
                        f" (level {tank['level_litres']} of"
                        f" {tank['capacity_litres']} litres)"
                    ),
                }
            )
        elif available_ml and demand_ml * 5 > available_ml * 4:
            warnings.append(
                {
                    "code": "tank_volume_near_available",
                    "message": (
                        f"tank {tank['code']}: cue volume {demand_ml} ml is over"
                        f" 80% of {available_ml} ml available"
                    ),
                }
            )
        if int(tank["level_bp"]) < 2000:
            warnings.append(
                {
                    "code": "tank_level_low",
                    "message": (
                        f"tank {tank['code']} level {tank['level_litres']} of"
                        f" {tank['capacity_litres']} litres is under 20%"
                    ),
                }
            )
        latest = _latest_quality_test(conn, tank_id)
        if latest is None:
            blockers.append(
                {
                    "code": "quality_test_missing",
                    "message": f"tank {tank['code']}: no water-quality test on record",
                }
            )
        else:
            expires = parse_date(str(latest["expires_on"]))
            if day > expires:
                blockers.append(
                    {
                        "code": "quality_test_expired",
                        "message": (
                            f"tank {tank['code']}: latest quality test"
                            f" {latest['code']} expired {latest['expires_on']}"
                        ),
                    }
                )
            elif (expires - day).days <= QUALITY_WARNING_DAYS:
                warnings.append(
                    {
                        "code": "quality_test_expiring",
                        "message": (
                            f"tank {tank['code']}: quality test {latest['code']}"
                            f" expires {latest['expires_on']}"
                            f" ({(expires - day).days} day(s) after {day.isoformat()})"
                        ),
                    }
                )
            if latest["cfu_state"] == "failing":
                blockers.append(
                    {
                        "code": "quality_cfu_over_limit",
                        "message": (
                            f"tank {tank['code']}: {latest['cfu_per_litre']} cfu/L"
                            f" at or over the {CFU_BLOCKER_PER_LITRE} cfu/L limit"
                        ),
                    }
                )
            elif latest["cfu_state"] == "warning":
                warnings.append(
                    {
                        "code": "quality_cfu_warning",
                        "message": (
                            f"tank {tank['code']}: {latest['cfu_per_litre']} cfu/L"
                            f" at or over the {CFU_WARNING_PER_LITRE} cfu/L warning"
                        ),
                    }
                )
            temperature = int(latest["temperature_c_x10"])
            if latest["temperature_state"] == "danger":
                blockers.append(
                    {
                        "code": "temperature_danger_band",
                        "message": (
                            f"tank {tank['code']}: stored water at"
                            f" {temperature / 10:.1f} C is in the 20.0-60.0 C"
                            " legionella danger band"
                        ),
                    }
                )
            elif TEMP_NEAR_BAND_C_X10 <= temperature < TEMP_SAFE_BELOW_C_X10:
                warnings.append(
                    {
                        "code": "temperature_near_danger_band",
                        "message": (
                            f"tank {tank['code']}: stored water at"
                            f" {temperature / 10:.1f} C is nearing the 20.0 C"
                            " danger band"
                        ),
                    }
                )
        dosing = _latest_dosing(conn, tank_id)
        if dosing is not None and dosing["in_band"] is False:
            warnings.append(
                {
                    "code": "dosing_out_of_band",
                    "message": (
                        f"tank {tank['code']}: latest {dosing['chemical']} dose"
                        f" {dosing['code']} at"
                        f" {int(dosing['concentration_ppm_x100']) / 100:.2f} ppm"
                        f" is {str(dosing['band_state']).replace('_', ' ')}"
                    ),
                }
            )
        tank_reports.append(
            {
                "tank_code": tank["code"],
                "tank_status": tank["status"],
                "capacity_litres": tank["capacity_litres"],
                "level_litres": tank["level_litres"],
                "reserve_litres": tank["reserve_litres"],
                "usable_capacity_litres": tank["usable_capacity_litres"],
                "available_litres": tank["available_litres"],
                "demand_ml": demand_ml,
                "latest_quality_test_code": latest["code"] if latest is not None else None,
                "latest_quality_expires_on": (latest["expires_on"] if latest is not None else None),
                "latest_cfu_per_litre": (latest["cfu_per_litre"] if latest is not None else None),
                "latest_temperature_c_x10": (
                    latest["temperature_c_x10"] if latest is not None else None
                ),
            }
        )
    pump_reports: list[dict[str, Any]] = []
    for pump_id, rig in sorted(pumps_seen.items(), key=lambda item: str(item[1]["pump_code"])):
        pump = get_pump(conn, str(rig["pump_code"]))
        pump_cues = [cue for cue in cues if int(cue["pump_id"]) == pump_id]
        peak_flow = _peak_simultaneous_flow(pump_cues)
        if peak_flow > int(pump["flow_l_min"]):
            blockers.append(
                {
                    "code": "pump_flow_insufficient",
                    "message": (
                        f"pump {pump['code']}: peak simultaneous demand"
                        f" {peak_flow} L/min over pump flow"
                        f" {pump['flow_l_min']} L/min"
                    ),
                }
            )
        elif peak_flow * 5 > int(pump["flow_l_min"]) * 4:
            warnings.append(
                {
                    "code": "pump_flow_near_limit",
                    "message": (
                        f"pump {pump['code']}: peak simultaneous demand"
                        f" {peak_flow} L/min is over 80% of pump flow"
                        f" {pump['flow_l_min']} L/min"
                    ),
                }
            )
        pump_reports.append(
            {
                "pump_code": pump["code"],
                "pump_status": pump["status"],
                "flow_l_min": pump["flow_l_min"],
                "pressure_bar_x10": pump["pressure_bar_x10"],
                "peak_simultaneous_flow_l_min": peak_flow,
            }
        )
    incidents = _open_incidents_for_plan(conn, plan, rigs)
    if incidents:
        named = ", ".join(
            f"{row['code']} ({row['severity']}, {row['status']})" for row in incidents
        )
        blockers.append({"code": "open_incidents", "message": f"open incident(s): {named}"})
    return {
        "plan_code": plan["code"],
        "title": plan["title"],
        "production_code": plan["production_code"],
        "status": plan["status"],
        "as_of": day.isoformat(),
        "operator_code": plan["operator_code"],
        "stage_area_m2_x10": plan["stage_area_m2_x10"],
        "floor_limit_kg_m2_x10": plan["floor_limit_kg_m2_x10"],
        "drainage_l_min": plan["drainage_l_min"],
        "cues": cue_reports,
        "tanks": tank_reports,
        "pumps": pump_reports,
        "simulation": simulation,
        "total_volume_ml": sum(int(cue["volume_ml"]) for cue in cues),
        "peak_standing_ml": peak_ml,
        "peak_at_seconds": simulation["peak_at_seconds"],
        "final_standing_ml": simulation["final_standing_ml"],
        "floor_load_kg_m2_x100": load_x100,
        "depth_mm_x100": depth_x100,
        "blockers": blockers,
        "warnings": warnings,
        "blocker_count": len(blockers),
        "warning_count": len(warnings),
        "ready": not blockers,
    }


def performance_readiness(
    conn: sqlite3.Connection, code: str, performance_id: int
) -> dict[str, Any]:
    """Whether one plan may run at one performance.

    The plan must be approved and still pass the readiness gate on
    the performance date, and the latest check of every one of the
    six kinds for that performance must be a pass. A missing kind
    blocks exactly like a failing one: unchecked is not checked.
    """
    plan = _plan_record(conn, code)
    performance = _performance(conn, performance_id)
    if int(performance["production_id"]) != int(plan["production_id"]):
        raise ValidationError(
            f"performance #{performance_id} belongs to"
            f" {performance['production_code']}, not {plan['production_code']}",
            code="performance_plan_mismatch",
        )
    starts = parse_datetime(str(performance["starts_at"]))
    blockers: list[dict[str, str]] = []
    if plan["status"] != "approved":
        blockers.append(
            {
                "code": "plan_not_approved",
                "message": f"plan is {plan['status']}, not approved",
            }
        )
    gate = readiness(conn, str(plan["code"]), as_of=starts.date().isoformat())
    blockers.extend(gate["blockers"])
    latest = _latest_checks(conn, int(plan["id"]), performance_id)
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
        "plan_code": plan["code"],
        "production_code": plan["production_code"],
        "performance_id": performance_id,
        "performance_starts_at": performance["starts_at"],
        "performance_status": performance["status"],
        "plan_status": plan["status"],
        "checks": check_reports,
        "peak_standing_ml": gate["peak_standing_ml"],
        "floor_load_kg_m2_x100": gate["floor_load_kg_m2_x100"],
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plans, spend, usage, diary risks.

    Fleet value counts the live (non-retired) tanks, pumps and
    rigs at purchase cost. Maintenance spend is completed work
    only; chemical spend is every dose logged. Expiring
    certifications are current records running out inside 30 days;
    already-expired ones are counted separately. Plans not ready
    are live plans whose readiness gate has blockers on ``as_of``.
    Attention counts what needs a person: open critical incidents,
    tanks whose water quality needs attention, overdue hire
    returns, and approved plans that no longer pass their gate.
    """
    day = parse_date(as_of, "as_of")
    asset_counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    maintenance_value = 0
    for asset_kind, table in _ASSET_TABLES.items():
        counts = {status: 0 for status in ASSET_STATUSES}
        for row in conn.execute(f"SELECT status, purchase_cost_cents FROM {table}").fetchall():
            counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "maintenance":
                maintenance_value += int(row["purchase_cost_cents"])
        asset_counts[asset_kind] = counts
    plan_counts = {status: 0 for status in PLAN_STATUSES}
    for row in conn.execute("SELECT status FROM water_plans").fetchall():
        plan_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM water_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM water_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    by_asset_kind = {kind: 0 for kind in ASSET_KINDS}
    for asset_kind in ASSET_KINDS:
        column = _ASSET_COLUMNS[asset_kind]
        row = conn.execute(
            "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM water_maintenance"
            f" WHERE status = 'done' AND {column} IS NOT NULL"
        ).fetchone()
        by_asset_kind[asset_kind] = int(row["total"])
    chemical_by_kind = {chemical: 0 for chemical in CHEMICALS}
    for row in conn.execute(
        "SELECT chemical, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM water_dosing GROUP BY chemical"
    ).fetchall():
        chemical_by_kind[str(row["chemical"])] = int(row["total"])
    usage = usage_report(conn)
    open_by_severity = {severity: 0 for severity in INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM water_incidents"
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
    quality = quality_report(conn, as_of=day.isoformat())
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
    for plan in list_plans(conn):
        if plan["status"] not in LIVE_PLAN_STATUSES:
            continue
        gate = readiness(conn, str(plan["code"]), as_of=day.isoformat())
        if gate["blockers"]:
            entry = {
                "plan_code": plan["code"],
                "status": plan["status"],
                "blocker_count": gate["blocker_count"],
                "blockers": gate["blockers"],
            }
            not_ready.append(entry)
            if plan["status"] == "approved":
                approved_blocked.append(entry)
    attention = (
        open_by_severity["critical"]
        + quality["attention_count"]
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
        "value_in_maintenance_cents": maintenance_value,
        "plan_counts": plan_counts,
        "maintenance_spend_cents": int(spend_row["total"]),
        "maintenance_by_kind_cents": by_kind,
        "maintenance_by_asset_kind_cents": by_asset_kind,
        "chemical_spend_cents": sum(chemical_by_kind.values()),
        "chemical_by_kind_cents": chemical_by_kind,
        "usage_litres": usage["total_litres_used"],
        "usage_cost_cents": usage["total_refill_cost_cents"],
        "usage_performances": usage["performance_count"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "expiring_certifications": expiring,
        "expiring_certification_count": len(expiring),
        "expired_certification_count": expired_count,
        "quality_attention": quality["attention"],
        "quality_attention_count": quality["attention_count"],
        "quality_due_soon_count": quality["due_soon_count"],
        "hires_out": hires_out,
        "hires_out_count": len(hires_out),
        "overdue_hires": overdue_hires,
        "overdue_hire_count": len(overdue_hires),
        "live_hire_fee_cents": live_fee,
        "live_hire_deposit_cents": live_deposit,
        "plans_not_ready": not_ready,
        "plans_not_ready_count": len(not_ready),
        "approved_blocked_count": len(approved_blocked),
        "attention_count": attention,
    }
