"""Temporary electrical power: generators, distribution and safety gates.

A temporary power plan is not a load list with a warning label. It
is a generator with a stated kVA rating and a headroom reserve it
may not spend, distribution boards fed by that generator (or by
mains), circuits with breakers and cable runs whose voltage drop
has been worked out, loads whose current follows from watts and
power factor, inspections and earth/RCD tests that are current,
and an approval signed by somebody other than the planner. This
module enforces that chain, and keeps the money exact in integer
cents.

House electrical model (simplified, stated as such)
---------------------------------------------------
Nominal voltages are ``SINGLE_PHASE_VOLTS = 230`` phase-to-neutral
and ``THREE_PHASE_VOLTS = 400`` phase-to-phase. A load of ``W``
watts at power factor ``pf`` (stored as ``pf_x100``, so 85 means
0.85) draws, per unit:

* single-phase: ``I = W / (230 * pf)`` amps;
* three-phase: ``I = W / (sqrt(3) * 400 * pf)`` amps per line.

Currents are carried as ``amps_x100`` integers, rounded half up.
Apparent power is ``VA = W / pf`` (also half up), so a generator's
demand is the sum of load VA, never the sum of watts: a poor power
factor spends generator capacity exactly as a bigger load does.
Generator rating is stored as ``kva_x10`` (1000 means 100.0 kVA);
the usable rating is the rating minus the generator's
``reserve_percent`` headroom, which no approved plan may spend.

Phase balance is judged per board and per generator from the
per-phase currents (a three-phase load adds its line current to
every phase). Imbalance is ``(max - min) / avg`` over the three
phases, carried in basis points: over 20% blocks approval, over
10% warns. A single loaded phase is therefore always imbalanced,
which is the point: spread single-phase loads across L1/L2/L3.

Cable runs are copper with resistivity
``COPPER_RHO_OHM_MM2_PER_M = 0.0175`` ohm*mm2/m. Length is stored
in tenths of a metre and cross-section in tenths of a square
millimetre (25 means 2.5 mm2). Voltage drop is
``2 * L * I * rho / A`` single-phase (out and back) and
``sqrt(3) * L * I * rho / A`` three-phase, expressed in basis
points of nominal voltage: over 5% blocks approval, over 3%
warns. Cable current ratings are the house table
``CABLE_RATING_AMPS`` by cross-section; only table sizes may be
registered, and a circuit current over its cable's rating blocks
approval (over 80% warns), exactly as a breaker overload does.

Earth and RCD tests are judged against house limits: an RCD must
trip at or under ``RCD_MAX_TRIP_MA = 30`` mA within
``RCD_MAX_TRIP_MS = 300`` ms, and earth resistance must be at or
under ``EARTH_MAX_OHMS_X100 = 10000`` (100.00 ohms). A test record
carries no stored verdict: pass is computed from the numbers, so
the numbers can never disagree with the verdict.

Rules are enforced, not merely recorded:

* a **generator** is rated in kVA with a fuel type, a reserve
  percentage and a tank. It walks ``active -> maintenance ->
  active`` under maintenance and hire damage, with ``retired``
  terminal. A generator in maintenance or retired takes no new
  boards, fuel, maintenance or hires;
* **boards** are fed by one generator or by mains (no generator),
  with a per-phase amp rating. **Circuits** sit on a board on
  phase L1, L2, L3 or three-phase, behind a breaker, optionally
  through a named cable run;
* a **plan** belongs to a production, names its planner, and
  walks ``draft -> assessed -> approved``, with ``retired`` from
  any live state. Assessment requires at least one load. Approval
  requires the readiness gate below with no blockers, and the
  approver must not be the planner (compared by name). An
  approved plan is frozen: no new loads. A failing check, a
  failing inspection or earth/RCD test on equipment the plan
  uses, or a critical incident drops it back to ``assessed`` at
  once -- approval never survives contrary evidence;
* **loads** sit on a circuit in a plan, optionally tied to one
  performance of the plan's production, with watts per unit,
  power factor, quantity and a load-shed priority (``critical``,
  ``important``, ``shed_first``). Circuit, board and generator
  loading in the gate counts this plan's loads plus the loads of
  every other approved plan sharing the equipment: two approved
  plans cannot each spend the same breaker;
* **inspections** (PAT and friends) attach to one generator,
  board or cable with a tested/expires window and a pass/fail
  result. The latest inspection per item governs: missing,
  failing or expired blocks approval of any plan using the item;
* **earth/RCD tests** attach to a board. The latest test of each
  kind governs, judged against the house limits above;
* **fuel logs** refuel a generator (litres in tenths, cost in
  cents, hours run since the last log in tenths). A refuel may
  not overfill a known tank. Consumption is litres over hours;
  cost per performance divides performance-attributed fuel cost
  by the performances it was attributed to;
* **checks** are the five pre-show kinds -- pre-show, phase
  balance, RCD test, earth test, fuel check. Performance
  readiness requires the latest check of every kind for that
  performance to pass, and counts only loads with no performance
  or that performance;
* **incidents** walk ``open -> under_review -> resolved`` against
  a plan, a generator, a board or a cable. Open incidents on the
  plan or its equipment block approval; critical incidents drop
  approved plans; resolution needs a resolver who is not the
  reporter;
* **maintenance** walks ``scheduled -> in_progress -> done``
  with a cancelled branch, against one generator, board or
  cable. Starting a service or repair takes an active item into
  ``maintenance``; finishing (or cancelling) the last in-progress
  job returns it to ``active``. Completed costs accumulate per
  item and per kind in exact cents; estimates never count;
* **hires** book one generator, board or cable out and back.
  Overlapping live hires of one item are refused, as are hires
  of maintenance or retired items. Returning an item damaged
  auto-files a medium incident in the actor's name and sends the
  item to maintenance. Fees and deposits total in exact cents;
  items out past their return date surface in the digest.

Reports cover per-plan readiness (blockers and warnings), the
load schedule per board or generator (per-phase amps, kVA, percent
loaded, imbalance), the load-shed plan (what to drop, in priority
order, to get under a stated kVA target), the fuel report, the
inspection report, and a digest of fleet value, spend, open
incidents, expiring inspections and hires.
"""

from __future__ import annotations

import math
import sqlite3
from datetime import date
from typing import Any

from cuelight import audit, productions
from cuelight.db import mutate
from cuelight.department import asset_column, maintenance_totals, unique_code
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

FUEL_TYPES = ("diesel", "petrol", "hvo", "gas")
EQUIPMENT_STATUSES = ("active", "maintenance", "retired")
PHASES = ("L1", "L2", "L3", "three_phase")
SINGLE_PHASES = ("L1", "L2", "L3")
PLAN_STATUSES = ("draft", "assessed", "approved", "retired")
LIVE_PLAN_STATUSES = ("draft", "assessed", "approved")
LOAD_PRIORITIES = ("critical", "important", "shed_first")
SHED_ORDER = ("shed_first", "important")
INSPECTION_KINDS = ("pat", "visual", "thermal", "load_bank")
INSPECTION_RESULTS = ("pass", "fail")
TEST_KINDS = ("rcd", "earth")
CHECK_KINDS = ("pre_show", "phase_balance", "rcd_test", "earth_test", "fuel_check")
CHECK_RESULTS = ("pass", "fail")
INCIDENT_SEVERITIES = ("low", "medium", "high", "critical")
INCIDENT_STATUSES = ("open", "under_review", "resolved")
OPEN_INCIDENT_STATUSES = ("open", "under_review")
MAINTENANCE_KINDS = ("service", "repair", "inspection", "load_test")
MAINTENANCE_STATUSES = ("scheduled", "in_progress", "done", "cancelled")
EQUIPMENT_DOWN_KINDS = ("service", "repair")
HIRE_STATUSES = ("booked", "out", "returned", "cancelled")
LIVE_HIRE_STATUSES = ("booked", "out")
HIRE_CONDITIONS = ("good", "worn", "damaged")
EQUIPMENT_KINDS = ("generator", "board", "cable")

SINGLE_PHASE_VOLTS = 230
THREE_PHASE_VOLTS = 400
COPPER_RHO_OHM_MM2_PER_M = 0.0175
# House cable current ratings, amps by cross-section in tenths of mm2.
CABLE_RATING_AMPS: dict[int, int] = {
    15: 16,
    25: 25,
    40: 32,
    60: 40,
    100: 63,
    160: 80,
    250: 100,
    350: 125,
    500: 160,
    700: 200,
    950: 250,
    1200: 300,
}
CIRCUIT_WARNING_BP = 8000
IMBALANCE_WARNING_BP = 1000
IMBALANCE_BLOCKER_BP = 2000
VOLTAGE_DROP_WARNING_BP = 300
VOLTAGE_DROP_BLOCKER_BP = 500
RCD_MAX_TRIP_MS = 300
RCD_MAX_TRIP_MA = 30
EARTH_MAX_OHMS_X100 = 10_000
LOW_FUEL_BP = 2500
LOW_PF_X100 = 80
WARNING_WINDOW_DAYS = 30
MAX_VALUE_CENTS = 100_000_000

_TABLES = {
    "generator": "power_generators",
    "board": "power_boards",
    "cable": "power_cables",
}
_LABELS = {"generator": "generator", "board": "board", "cable": "cable"}


# ------------------------------------------------------------------ physics


def _half_up(value: float) -> int:
    """Round half up (not banker's), matching the money helpers."""
    return math.floor(value + 0.5)


def load_current_amps_x100(watts: int, pf_x100: int, phase: str) -> int:
    """Current of one load unit in hundredths of an amp, half up.

    Single-phase ``I = W / (230 * pf)``; three-phase line current
    ``I = W / (sqrt(3) * 400 * pf)``, with ``pf = pf_x100 / 100``.
    """
    bounded_int(watts, "watts", minimum=0, maximum=100_000_000)
    bounded_int(pf_x100, "pf_x100", minimum=1, maximum=100)
    choice(phase, PHASES, "phase")
    pf = pf_x100 / 100
    if phase == "three_phase":
        amps = watts / (math.sqrt(3) * THREE_PHASE_VOLTS * pf)
    else:
        amps = watts / (SINGLE_PHASE_VOLTS * pf)
    return _half_up(amps * 100)


def apparent_power_va(watts: int, pf_x100: int) -> int:
    """Apparent power ``VA = W / pf``, rounded half up to whole VA."""
    bounded_int(watts, "watts", minimum=0, maximum=100_000_000)
    bounded_int(pf_x100, "pf_x100", minimum=1, maximum=100)
    return _half_up(watts * 100 / pf_x100)


def generator_rating_va(kva_x10: int) -> int:
    """Nameplate rating in VA from tenths of a kVA."""
    bounded_int(kva_x10, "kva_x10", minimum=0, maximum=10_000_000)
    return kva_x10 * 100


def generator_usable_va(kva_x10: int, reserve_percent: int) -> int:
    """Rating minus the headroom reserve, in VA, rounded half up."""
    bounded_int(reserve_percent, "reserve_percent", minimum=0, maximum=90)
    return _half_up(generator_rating_va(kva_x10) * (100 - reserve_percent) / 100)


def phase_imbalance_bp(l1_amps_x100: int, l2_amps_x100: int, l3_amps_x100: int) -> int:
    """Imbalance ``(max - min) / avg`` in basis points, half up.

    Zero load is perfectly balanced (0 bp) rather than undefined;
    load on one phase only is 30000 bp (300%), far over the gate.
    """
    for value in (l1_amps_x100, l2_amps_x100, l3_amps_x100):
        bounded_int(value, "amps_x100", minimum=0, maximum=100_000_000)
    total = l1_amps_x100 + l2_amps_x100 + l3_amps_x100
    if total == 0:
        return 0
    spread = max(l1_amps_x100, l2_amps_x100, l3_amps_x100) - min(
        l1_amps_x100, l2_amps_x100, l3_amps_x100
    )
    return _half_up(spread * 3 * 10_000 / total)


def cable_rating_amps(cross_section_mm2_x10: int) -> int:
    """House current rating for a table cross-section, in amps."""
    if cross_section_mm2_x10 not in CABLE_RATING_AMPS:
        sizes = ", ".join(str(size / 10) for size in sorted(CABLE_RATING_AMPS))
        raise ValidationError(
            f"cross_section_mm2_x10 must be a house cable size ({sizes} mm2)",
            code="bad_cable_size",
        )
    return CABLE_RATING_AMPS[cross_section_mm2_x10]


def voltage_drop_bp(
    length_m_x10: int, cross_section_mm2_x10: int, amps_x100: int, phase: str
) -> int:
    """Voltage drop in basis points of nominal voltage, half up.

    Single-phase drop is ``2 * L * I * rho / A`` volts against
    230 V (the factor 2 is the return conductor); three-phase is
    ``sqrt(3) * L * I * rho / A`` against 400 V, with copper
    ``rho = 0.0175`` ohm*mm2/m, ``L`` in metres, ``A`` in mm2.
    """
    bounded_int(length_m_x10, "length_m_x10", minimum=0, maximum=10_000_000)
    cable_rating_amps(cross_section_mm2_x10)
    bounded_int(amps_x100, "amps_x100", minimum=0, maximum=100_000_000)
    choice(phase, PHASES, "phase")
    length_m = length_m_x10 / 10
    area_mm2 = cross_section_mm2_x10 / 10
    amps = amps_x100 / 100
    if phase == "three_phase":
        drop_volts = math.sqrt(3) * length_m * amps * COPPER_RHO_OHM_MM2_PER_M / area_mm2
        nominal = THREE_PHASE_VOLTS
    else:
        drop_volts = 2 * length_m * amps * COPPER_RHO_OHM_MM2_PER_M / area_mm2
        nominal = SINGLE_PHASE_VOLTS
    return _half_up(drop_volts / nominal * 10_000)


def consumption_litres_per_hour_x100(litres_x10: int, hours_run_x10: int) -> int | None:
    """Fuel burn in hundredths of a litre per hour, half up.

    ``None`` when no running hours were logged: a rate over zero
    hours is unknown, not zero.
    """
    bounded_int(litres_x10, "litres_x10", minimum=0, maximum=100_000_000)
    bounded_int(hours_run_x10, "hours_run_x10", minimum=0, maximum=100_000_000)
    if hours_run_x10 == 0:
        return None
    return _half_up(litres_x10 * 100 / hours_run_x10)


def _percent_bp(part: int, whole: int) -> int:
    """``part / whole`` in basis points, half up; 0 of nothing is 0."""
    if whole <= 0:
        return 0
    return _half_up(part * 10_000 / whole)


# ----------------------------------------------------------------- fetchers


def _record(conn: sqlite3.Connection, kind: str, code: str) -> dict[str, Any]:
    row = conn.execute(
        f"SELECT * FROM {_TABLES[kind]} WHERE code = ?",
        (clean_code(code, f"{kind} code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"{_LABELS[kind]} {code} not found", code=f"power_{kind}_not_found")
    return dict(row)


def _generator_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    return _record(conn, "generator", code)


def _board_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT b.*, g.code AS generator_code, g.status AS generator_status"
        " FROM power_boards b LEFT JOIN power_generators g"
        " ON g.id = b.generator_id WHERE b.code = ?",
        (clean_code(code, "board code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"board {code} not found", code="power_board_not_found")
    return dict(row)


def _cable_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    return _record(conn, "cable", code)


def _circuit_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT c.*, b.code AS board_code, b.generator_id AS generator_id,"
        " g.code AS generator_code, cb.code AS cable_code"
        " FROM power_circuits c JOIN power_boards b ON b.id = c.board_id"
        " LEFT JOIN power_generators g ON g.id = b.generator_id"
        " LEFT JOIN power_cables cb ON cb.id = c.cable_id WHERE c.code = ?",
        (clean_code(code, "circuit code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"circuit {code} not found", code="power_circuit_not_found")
    return dict(row)


def _plan_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT p.*, pr.code AS production_code, pr.status AS production_status"
        " FROM power_plans p JOIN productions pr ON pr.id = p.production_id"
        " WHERE p.code = ?",
        (clean_code(code, "plan code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power plan {code} not found", code="power_plan_not_found")
    return dict(row)


def _load_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT l.*, p.code AS plan_code, c.code AS circuit_code,"
        " c.phase AS phase, c.board_id AS board_id, b.code AS board_code,"
        " b.generator_id AS generator_id, g.code AS generator_code,"
        " pf.starts_at AS performance_starts_at"
        " FROM power_loads l JOIN power_plans p ON p.id = l.plan_id"
        " JOIN power_circuits c ON c.id = l.circuit_id"
        " JOIN power_boards b ON b.id = c.board_id"
        " LEFT JOIN power_generators g ON g.id = b.generator_id"
        " LEFT JOIN performances pf ON pf.id = l.performance_id"
        " WHERE l.code = ?",
        (clean_code(code, "load code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power load {code} not found", code="power_load_not_found")
    return _load_view(dict(row))


def _load_view(view: dict[str, Any]) -> dict[str, Any]:
    per_unit = load_current_amps_x100(int(view["watts"]), int(view["pf_x100"]), str(view["phase"]))
    view["amps_x100_per_unit"] = per_unit
    view["amps_x100"] = per_unit * int(view["quantity"])
    view["total_watts"] = int(view["watts"]) * int(view["quantity"])
    view["va"] = apparent_power_va(int(view["total_watts"]), int(view["pf_x100"]))
    view["kva_x100"] = _half_up(int(view["va"]) / 10)
    return view


def _inspection_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, g.code AS generator_code, b.code AS board_code,"
        " cb.code AS cable_code FROM power_inspections i"
        " LEFT JOIN power_generators g ON g.id = i.generator_id"
        " LEFT JOIN power_boards b ON b.id = i.board_id"
        " LEFT JOIN power_cables cb ON cb.id = i.cable_id WHERE i.code = ?",
        (clean_code(code, "inspection code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"inspection {code} not found", code="power_inspection_not_found")
    return _equipment_view(dict(row))


def _test_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT t.*, b.code AS board_code FROM power_tests t"
        " JOIN power_boards b ON b.id = t.board_id WHERE t.code = ?",
        (clean_code(code, "test code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power test {code} not found", code="power_test_not_found")
    return _test_view(dict(row))


def _test_view(view: dict[str, Any]) -> dict[str, Any]:
    if view["kind"] == "rcd":
        view["passed"] = (
            int(view["rcd_trip_ms"]) <= RCD_MAX_TRIP_MS
            and int(view["rcd_trip_ma"]) <= RCD_MAX_TRIP_MA
        )
    else:
        view["passed"] = int(view["earth_ohms_x100"]) <= EARTH_MAX_OHMS_X100
    return view


def _fuel_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT f.*, g.code AS generator_code,"
        " pf.starts_at AS performance_starts_at FROM power_fuel f"
        " JOIN power_generators g ON g.id = f.generator_id"
        " LEFT JOIN performances pf ON pf.id = f.performance_id"
        " WHERE f.code = ?",
        (clean_code(code, "fuel code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"fuel log {code} not found", code="power_fuel_not_found")
    view = dict(row)
    view["litres_per_hour_x100"] = consumption_litres_per_hour_x100(
        int(view["litres_x10"]), int(view["hours_run_x10"])
    )
    return view


def _check_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT k.*, p.code AS plan_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM power_checks k"
        " JOIN power_plans p ON p.id = k.plan_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        " LEFT JOIN productions pr ON pr.id = pf.production_id WHERE k.code = ?",
        (clean_code(code, "check code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power check {code} not found", code="power_check_not_found")
    return dict(row)


def _incident_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT i.*, p.code AS plan_code, g.code AS generator_code,"
        " b.code AS board_code, cb.code AS cable_code"
        " FROM power_incidents i"
        " LEFT JOIN power_plans p ON p.id = i.plan_id"
        " LEFT JOIN power_generators g ON g.id = i.generator_id"
        " LEFT JOIN power_boards b ON b.id = i.board_id"
        " LEFT JOIN power_cables cb ON cb.id = i.cable_id WHERE i.code = ?",
        (clean_code(code, "incident code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power incident {code} not found", code="power_incident_not_found")
    return dict(row)


def _maintenance_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT m.*, g.code AS generator_code, g.status AS generator_status,"
        " b.code AS board_code, b.status AS board_status,"
        " cb.code AS cable_code, cb.status AS cable_status"
        " FROM power_maintenance m"
        " LEFT JOIN power_generators g ON g.id = m.generator_id"
        " LEFT JOIN power_boards b ON b.id = m.board_id"
        " LEFT JOIN power_cables cb ON cb.id = m.cable_id WHERE m.code = ?",
        (clean_code(code, "maintenance code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(
            f"power maintenance {code} not found", code="power_maintenance_not_found"
        )
    return _equipment_view(dict(row))


def _hire_record(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    row = conn.execute(
        "SELECT h.*, g.code AS generator_code, g.status AS generator_status,"
        " b.code AS board_code, b.status AS board_status,"
        " cb.code AS cable_code, cb.status AS cable_status"
        " FROM power_hires h"
        " LEFT JOIN power_generators g ON g.id = h.generator_id"
        " LEFT JOIN power_boards b ON b.id = h.board_id"
        " LEFT JOIN power_cables cb ON cb.id = h.cable_id WHERE h.code = ?",
        (clean_code(code, "hire code"),),
    ).fetchone()
    if row is None:
        raise NotFoundError(f"power hire {code} not found", code="power_hire_not_found")
    return _equipment_view(dict(row))


def _equipment_view(view: dict[str, Any]) -> dict[str, Any]:
    """Name the one equipment item a polymorphic row points at."""
    for kind in EQUIPMENT_KINDS:
        if view.get(f"{kind}_id") is not None:
            view["equipment_kind"] = kind
            view["equipment_code"] = view.get(f"{kind}_code")
            view["equipment_status"] = view.get(f"{kind}_status")
            return view
    view["equipment_kind"] = None
    view["equipment_code"] = None
    view["equipment_status"] = None
    return view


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


def _resolve_equipment(
    conn: sqlite3.Connection,
    *,
    generator_code: str | None,
    board_code: str | None,
    cable_code: str | None,
) -> tuple[str, dict[str, Any]]:
    """Resolve exactly one of generator/board/cable to (kind, record)."""
    given = [
        (kind, code)
        for kind, code in (
            ("generator", generator_code),
            ("board", board_code),
            ("cable", cable_code),
        )
        if code is not None
    ]
    if len(given) != 1:
        raise ValidationError(
            "exactly one of generator, board or cable is required",
            code="equipment_required",
        )
    kind, code = given[0]
    if kind == "board":
        return kind, _board_record(conn, code)
    return kind, _record(conn, kind, code)


def _refuse_retired_plan(plan: dict[str, Any], what: str) -> None:
    if plan["status"] == "retired":
        raise StateError(
            f"power plan {plan['code']} is retired; no new {what}", code="power_plan_retired"
        )


def _refuse_frozen_plan(plan: dict[str, Any], what: str) -> None:
    """Approved plans are frozen; retired plans take nothing new."""
    _refuse_retired_plan(plan, what)
    if plan["status"] == "approved":
        raise StateError(
            f"power plan {plan['code']} is approved and frozen; no new {what}",
            code="power_plan_approved",
        )


def _drop_approved_plan(
    conn: sqlite3.Connection, actor: str, plan: dict[str, Any], reason: str
) -> bool:
    """Drop an approved plan back to assessed; call inside mutate."""
    if plan["status"] != "approved":
        return False
    conn.execute(
        "UPDATE power_plans SET status = 'assessed', approved_by = '' WHERE id = ?",
        (plan["id"],),
    )
    audit.record(
        conn,
        actor,
        "power.plan_unapproved",
        "power_plan",
        int(plan["id"]),
        {"code": plan["code"], "reason": reason, "was_approved_by": plan["approved_by"]},
    )
    return True


def _plans_using_equipment(
    conn: sqlite3.Connection, kind: str, equipment_id: int
) -> list[dict[str, Any]]:
    """Approved plans whose loads touch one equipment item."""
    if kind == "generator":
        where = "b.generator_id = ?"
    elif kind == "board":
        where = "c.board_id = ?"
    else:
        where = "c.cable_id = ?"
    rows = conn.execute(
        "SELECT DISTINCT p.code FROM power_plans p"
        " JOIN power_loads l ON l.plan_id = p.id"
        " JOIN power_circuits c ON c.id = l.circuit_id"
        f" JOIN power_boards b ON b.id = c.board_id WHERE {where}"
        " AND p.status = 'approved' ORDER BY p.code",
        (equipment_id,),
    ).fetchall()
    return [_plan_record(conn, str(row["code"])) for row in rows]


def _drop_plans_for_equipment(
    conn: sqlite3.Connection, actor: str, kind: str, equipment_id: int, reason: str
) -> list[str]:
    """Drop approved plans using one item; call inside mutate."""
    dropped: list[str] = []
    for plan in _plans_using_equipment(conn, kind, equipment_id):
        if _drop_approved_plan(conn, actor, plan, reason):
            dropped.append(str(plan["code"]))
    return dropped


_ASSET_COLUMNS = {"generator": "generator_id", "board": "board_id", "cable": "cable_id"}

_EXISTS_CODES = {
    "power_generators": "power_generator_exists",
    "power_boards": "power_board_exists",
    "power_cables": "power_cable_exists",
    "power_circuits": "power_circuit_exists",
    "power_plans": "power_plan_exists",
    "power_loads": "power_load_exists",
    "power_inspections": "power_inspection_exists",
    "power_tests": "power_test_exists",
    "power_fuel": "power_fuel_exists",
    "power_checks": "power_check_exists",
    "power_incidents": "power_incident_exists",
    "power_maintenance": "power_maintenance_exists",
    "power_hires": "power_hire_exists",
}


def _open_incident_count(conn: sqlite3.Connection, kind: str, equipment_id: int) -> int:
    row = conn.execute(
        f"SELECT COUNT(*) AS n FROM power_incidents WHERE {kind}_id = ?"
        " AND status IN ('open', 'under_review')",
        (equipment_id,),
    ).fetchone()
    return int(row["n"]) if row is not None else 0


def _latest_inspection(
    conn: sqlite3.Connection, kind: str, equipment_id: int
) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT i.*, g.code AS generator_code, b.code AS board_code,"
        " cb.code AS cable_code FROM power_inspections i"
        " LEFT JOIN power_generators g ON g.id = i.generator_id"
        " LEFT JOIN power_boards b ON b.id = i.board_id"
        " LEFT JOIN power_cables cb ON cb.id = i.cable_id"
        f" WHERE i.{kind}_id = ? ORDER BY i.tested_on DESC, i.id DESC LIMIT 1",
        (equipment_id,),
    ).fetchone()
    return _equipment_view(dict(row)) if row is not None else None


# --------------------------------------------------------------- generators


def _generator_view(conn: sqlite3.Connection, generator: dict[str, Any]) -> dict[str, Any]:
    view = dict(generator)
    view["rating_va"] = generator_rating_va(int(view["kva_x10"]))
    view["usable_va"] = generator_usable_va(int(view["kva_x10"]), int(view["reserve_percent"]))
    view["usable_kva_x10"] = _half_up(int(view["usable_va"]) / 100)
    tank = int(view["tank_litres_x10"])
    view["fuel_percent_bp"] = _percent_bp(int(view["fuel_litres_x10"]), tank) if tank else None
    view["low_fuel"] = bool(tank) and int(view["fuel_percent_bp"] or 0) < LOW_FUEL_BP
    total, by_kind = maintenance_totals(
        conn,
        "power_maintenance",
        asset_column(_ASSET_COLUMNS, "generator"),
        int(view["id"]),
        MAINTENANCE_KINDS,
        allowed_tables=frozenset({"power_maintenance"}),
        allowed_columns=frozenset(_ASSET_COLUMNS.values()),
    )
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "generator", int(view["id"]))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM power_boards WHERE generator_id = ?", (view["id"],)
    ).fetchone()
    view["board_count"] = int(row["n"]) if row is not None else 0
    latest = _latest_inspection(conn, "generator", int(view["id"]))
    view["latest_inspection_code"] = latest["code"] if latest is not None else None
    view["latest_inspection_result"] = latest["result"] if latest is not None else None
    view["latest_inspection_expires_on"] = latest["expires_on"] if latest is not None else None
    return view


def add_generator(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    kva_x10: int,
    fuel_type: str = "diesel",
    reserve_percent: int = 20,
    tank_litres_x10: int = 0,
    fuel_litres_x10: int = 0,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one generator, active, with its headroom reserve."""
    actor = require_actor(actor)
    generator_code = clean_code(code, "generator code")
    choice(fuel_type, FUEL_TYPES, "fuel_type")
    bounded_int(kva_x10, "kva_x10", minimum=10, maximum=100_000)
    bounded_int(reserve_percent, "reserve_percent", minimum=0, maximum=90)
    bounded_int(tank_litres_x10, "tank_litres_x10", minimum=0, maximum=10_000_000)
    bounded_int(fuel_litres_x10, "fuel_litres_x10", minimum=0, maximum=10_000_000)
    if tank_litres_x10 and fuel_litres_x10 > tank_litres_x10:
        raise ValidationError("fuel_litres_x10 exceeds tank_litres_x10", code="fuel_over_tank")
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        unique_code(conn, "power_generators", generator_code, "generator", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_generators (code, name, kva_x10, fuel_type,"
            " reserve_percent, tank_litres_x10, fuel_litres_x10,"
            " purchase_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                generator_code,
                clean_text(name, "name"),
                kva_x10,
                fuel_type,
                reserve_percent,
                tank_litres_x10,
                fuel_litres_x10,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.generator_add",
            "power_generator",
            int(cursor.lastrowid or 0),
            {"code": generator_code, "kva_x10": kva_x10, "reserve_percent": reserve_percent},
        )
    return get_generator(conn, generator_code)


def get_generator(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One generator with usable rating, fuel state and spend."""
    return _generator_view(conn, _generator_record(conn, code))


def list_generators(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    fuel_type: str | None = None,
) -> list[dict[str, Any]]:
    """Generators by code, optionally filtered."""
    if status is not None:
        choice(status, EQUIPMENT_STATUSES, "status")
    if fuel_type is not None:
        choice(fuel_type, FUEL_TYPES, "fuel_type")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if fuel_type is not None:
        clauses.append("fuel_type = ?")
        params.append(fuel_type)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT code FROM power_generators {where} ORDER BY code", params
    ).fetchall()
    return [get_generator(conn, str(row["code"])) for row in rows]


def _retire_equipment(conn: sqlite3.Connection, actor: str, kind: str, code: str) -> None:
    """Retire one item; refused while out on hire or in work."""
    actor = require_actor(actor)
    item = _record(conn, kind, code)
    label = _LABELS[kind]
    if item["status"] == "retired":
        raise StateError(f"{label} {item['code']} is already retired", code="no_change")
    out = conn.execute(
        f"SELECT code FROM power_hires WHERE {kind}_id = ? AND status = 'out'" " ORDER BY code",
        (item["id"],),
    ).fetchone()
    if out is not None:
        raise StateError(
            f"{label} {item['code']} is out on hire {out['code']}",
            code=f"power_{kind}_on_hire",
        )
    working = conn.execute(
        f"SELECT code FROM power_maintenance WHERE {kind}_id = ?"
        " AND status = 'in_progress' ORDER BY code",
        (item["id"],),
    ).fetchone()
    if working is not None:
        raise StateError(
            f"{label} {item['code']} has maintenance {working['code']} in progress",
            code=f"power_{kind}_in_maintenance",
        )
    with mutate(conn):
        conn.execute(f"UPDATE {_TABLES[kind]} SET status = 'retired' WHERE id = ?", (item["id"],))
        audit.record(
            conn,
            actor,
            f"power.{kind}_retire",
            f"power_{kind}",
            int(item["id"]),
            {"code": item["code"], "from": item["status"]},
        )


def retire_generator(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a generator; retirement is terminal."""
    _retire_equipment(conn, actor, "generator", code)
    return get_generator(conn, code)


# ------------------------------------------------------------------- boards


def _board_view(conn: sqlite3.Connection, board: dict[str, Any]) -> dict[str, Any]:
    view = dict(board)
    # Per-phase rating: a balanced three-phase board of R amps per
    # phase carries sqrt(3) * 400 * R VA in total.
    view["capacity_va"] = _half_up(math.sqrt(3) * THREE_PHASE_VOLTS * int(view["rating_amps"]))
    total, by_kind = maintenance_totals(
        conn,
        "power_maintenance",
        asset_column(_ASSET_COLUMNS, "board"),
        int(view["id"]),
        MAINTENANCE_KINDS,
        allowed_tables=frozenset({"power_maintenance"}),
        allowed_columns=frozenset(_ASSET_COLUMNS.values()),
    )
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "board", int(view["id"]))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM power_circuits WHERE board_id = ?", (view["id"],)
    ).fetchone()
    view["circuit_count"] = int(row["n"]) if row is not None else 0
    latest = _latest_inspection(conn, "board", int(view["id"]))
    view["latest_inspection_code"] = latest["code"] if latest is not None else None
    view["latest_inspection_result"] = latest["result"] if latest is not None else None
    view["latest_inspection_expires_on"] = latest["expires_on"] if latest is not None else None
    return view


def add_board(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    rating_amps: int,
    generator_code: str | None = None,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one distribution board, fed by a generator or mains.

    ``generator_code=None`` means mains-fed: no generator headroom
    gate applies, but board, breaker, cable and phase gates do.
    """
    actor = require_actor(actor)
    board_code = clean_code(code, "board code")
    bounded_int(rating_amps, "rating_amps", minimum=1, maximum=5000)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    generator: dict[str, Any] | None = None
    if generator_code is not None:
        generator = _generator_record(conn, generator_code)
        if generator["status"] != "active":
            raise StateError(
                f"generator {generator['code']} is {generator['status']};"
                " boards need an active generator",
                code="power_generator_not_active",
            )
    with mutate(conn):
        unique_code(conn, "power_boards", board_code, "board", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_boards (code, name, generator_id, rating_amps,"
            " purchase_cost_cents, notes) VALUES (?, ?, ?, ?, ?, ?)",
            (
                board_code,
                clean_text(name, "name"),
                int(generator["id"]) if generator is not None else None,
                rating_amps,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.board_add",
            "power_board",
            int(cursor.lastrowid or 0),
            {
                "code": board_code,
                "generator": generator["code"] if generator is not None else None,
                "rating_amps": rating_amps,
            },
        )
    return get_board(conn, board_code)


def get_board(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One board with capacity, spend and inspection state."""
    return _board_view(conn, _board_record(conn, code))


def list_boards(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    generator_code: str | None = None,
    mains_only: bool = False,
) -> list[dict[str, Any]]:
    """Boards by code, optionally filtered."""
    if status is not None:
        choice(status, EQUIPMENT_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if generator_code is not None:
        clauses.append("generator_id = ?")
        params.append(_generator_record(conn, generator_code)["id"])
    if mains_only:
        clauses.append("generator_id IS NULL")
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM power_boards {where} ORDER BY code", params).fetchall()
    return [get_board(conn, str(row["code"])) for row in rows]


def retire_board(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a board; retirement is terminal."""
    _retire_equipment(conn, actor, "board", code)
    return get_board(conn, code)


# ------------------------------------------------------------------- cables


def _cable_view(conn: sqlite3.Connection, cable: dict[str, Any]) -> dict[str, Any]:
    view = dict(cable)
    view["rating_amps"] = cable_rating_amps(int(view["cross_section_mm2_x10"]))
    total, by_kind = maintenance_totals(
        conn,
        "power_maintenance",
        asset_column(_ASSET_COLUMNS, "cable"),
        int(view["id"]),
        MAINTENANCE_KINDS,
        allowed_tables=frozenset({"power_maintenance"}),
        allowed_columns=frozenset(_ASSET_COLUMNS.values()),
    )
    view["maintenance_cost_cents"] = total
    view["maintenance_by_kind_cents"] = by_kind
    view["open_incident_count"] = _open_incident_count(conn, "cable", int(view["id"]))
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM power_circuits WHERE cable_id = ?", (view["id"],)
    ).fetchone()
    view["circuit_count"] = int(row["n"]) if row is not None else 0
    latest = _latest_inspection(conn, "cable", int(view["id"]))
    view["latest_inspection_code"] = latest["code"] if latest is not None else None
    view["latest_inspection_result"] = latest["result"] if latest is not None else None
    view["latest_inspection_expires_on"] = latest["expires_on"] if latest is not None else None
    return view


def add_cable(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    name: str,
    length_m_x10: int,
    cross_section_mm2_x10: int,
    purchase_cost_cents: int = 0,
    notes: str = "",
) -> dict[str, Any]:
    """Register one copper cable run of a house cross-section."""
    actor = require_actor(actor)
    cable_code = clean_code(code, "cable code")
    bounded_int(length_m_x10, "length_m_x10", minimum=1, maximum=100_000)
    rating = cable_rating_amps(cross_section_mm2_x10)
    bounded_cents(purchase_cost_cents, "purchase_cost_cents", maximum=MAX_VALUE_CENTS)
    with mutate(conn):
        unique_code(conn, "power_cables", cable_code, "cable", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_cables (code, name, length_m_x10,"
            " cross_section_mm2_x10, purchase_cost_cents, notes)"
            " VALUES (?, ?, ?, ?, ?, ?)",
            (
                cable_code,
                clean_text(name, "name"),
                length_m_x10,
                cross_section_mm2_x10,
                purchase_cost_cents,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.cable_add",
            "power_cable",
            int(cursor.lastrowid or 0),
            {"code": cable_code, "length_m_x10": length_m_x10, "rating_amps": rating},
        )
    return get_cable(conn, cable_code)


def get_cable(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One cable with its house rating, spend and inspection state."""
    return _cable_view(conn, _cable_record(conn, code))


def list_cables(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    cross_section_mm2_x10: int | None = None,
) -> list[dict[str, Any]]:
    """Cables by code, optionally filtered."""
    if status is not None:
        choice(status, EQUIPMENT_STATUSES, "status")
    if cross_section_mm2_x10 is not None:
        cable_rating_amps(cross_section_mm2_x10)
    clauses: list[str] = []
    params: list[Any] = []
    if status is not None:
        clauses.append("status = ?")
        params.append(status)
    if cross_section_mm2_x10 is not None:
        clauses.append("cross_section_mm2_x10 = ?")
        params.append(cross_section_mm2_x10)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(f"SELECT code FROM power_cables {where} ORDER BY code", params).fetchall()
    return [get_cable(conn, str(row["code"])) for row in rows]


def retire_cable(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a cable; retirement is terminal."""
    _retire_equipment(conn, actor, "cable", code)
    return get_cable(conn, code)


# ----------------------------------------------------------------- circuits


def add_circuit(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    board_code: str,
    name: str,
    phase: str = "L1",
    breaker_amps: int,
    cable_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Add one circuit to a board, behind a breaker, via a cable."""
    actor = require_actor(actor)
    circuit_code = clean_code(code, "circuit code")
    choice(phase, PHASES, "phase")
    bounded_int(breaker_amps, "breaker_amps", minimum=1, maximum=5000)
    board = _board_record(conn, board_code)
    if board["status"] == "retired":
        raise StateError(
            f"board {board['code']} is retired; no new circuits",
            code="power_board_retired",
        )
    cable: dict[str, Any] | None = None
    if cable_code is not None:
        cable = _cable_record(conn, cable_code)
        if cable["status"] == "retired":
            raise StateError(f"cable {cable['code']} is retired", code="power_cable_retired")
    with mutate(conn):
        unique_code(conn, "power_circuits", circuit_code, "circuit", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_circuits (code, board_id, cable_id, name, phase,"
            " breaker_amps, notes) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                circuit_code,
                board["id"],
                int(cable["id"]) if cable is not None else None,
                clean_text(name, "name"),
                phase,
                breaker_amps,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.circuit_add",
            "power_circuit",
            int(cursor.lastrowid or 0),
            {
                "code": circuit_code,
                "board": board["code"],
                "phase": phase,
                "breaker_amps": breaker_amps,
                "cable": cable["code"] if cable is not None else None,
            },
        )
    return _circuit_record(conn, circuit_code)


def get_circuit(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One circuit with board, generator and cable codes resolved."""
    return _circuit_record(conn, code)


def list_circuits(
    conn: sqlite3.Connection,
    *,
    board_code: str | None = None,
    phase: str | None = None,
    cable_code: str | None = None,
) -> list[dict[str, Any]]:
    """Circuits by board and code, optionally filtered."""
    if phase is not None:
        choice(phase, PHASES, "phase")
    clauses: list[str] = []
    params: list[Any] = []
    if board_code is not None:
        clauses.append("c.board_id = ?")
        params.append(_board_record(conn, board_code)["id"])
    if phase is not None:
        clauses.append("c.phase = ?")
        params.append(phase)
    if cable_code is not None:
        clauses.append("c.cable_id = ?")
        params.append(_cable_record(conn, cable_code)["id"])
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT c.*, b.code AS board_code, b.generator_id AS generator_id,"
        " g.code AS generator_code, cb.code AS cable_code"
        " FROM power_circuits c JOIN power_boards b ON b.id = c.board_id"
        " LEFT JOIN power_generators g ON g.id = b.generator_id"
        f" LEFT JOIN power_cables cb ON cb.id = c.cable_id {where}"
        " ORDER BY b.code, c.phase, c.code",
        params,
    ).fetchall()
    return [dict(row) for row in rows]


# -------------------------------------------------------------------- plans


def add_plan(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    production_code: str,
    title: str,
    planner: str,
    notes: str = "",
) -> dict[str, Any]:
    """Open a power plan in draft for one production."""
    actor = require_actor(actor)
    plan_code = clean_code(code, "plan code")
    production = productions.get_production(conn, production_code)
    if production["status"] in productions.FROZEN:
        raise StateError(
            f"production {production['code']} is {production['status']}",
            code="production_frozen",
        )
    with mutate(conn):
        unique_code(conn, "power_plans", plan_code, "power plan", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_plans (code, production_id, title, planner, notes)"
            " VALUES (?, ?, ?, ?, ?)",
            (
                plan_code,
                production["id"],
                clean_text(title, "title"),
                clean_text(planner, "planner"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.plan_add",
            "power_plan",
            int(cursor.lastrowid or 0),
            {"code": plan_code, "production": production["code"], "planner": planner},
        )
    return get_plan(conn, plan_code)


def get_plan(conn: sqlite3.Connection, code: str) -> dict[str, Any]:
    """One plan with its loads and gate counts."""
    plan = _plan_record(conn, code)
    plan["loads"] = list_loads(conn, plan_code=str(plan["code"]))
    plan["load_count"] = len(plan["loads"])
    plan["total_watts"] = sum(int(load["total_watts"]) for load in plan["loads"])
    plan["total_va"] = sum(int(load["va"]) for load in plan["loads"])
    plan["total_kva_x100"] = _half_up(int(plan["total_va"]) / 10)
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM power_incidents WHERE plan_id = ?"
        " AND status IN ('open', 'under_review')",
        (plan["id"],),
    ).fetchone()
    plan["open_incident_count"] = int(row["n"]) if row is not None else 0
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
    rows = conn.execute(f"SELECT code FROM power_plans {where} ORDER BY code", params).fetchall()
    return [get_plan(conn, str(row["code"])) for row in rows]


def assess_plan(conn: sqlite3.Connection, actor: str, code: str, *, as_of: str) -> dict[str, Any]:
    """Move a draft plan to assessed; it needs loads to assess."""
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    plan = _plan_record(conn, code)
    if plan["status"] == "assessed":
        raise StateError(f"power plan {plan['code']} is already assessed", code="no_change")
    _refuse_frozen_plan(plan, "assessment")
    if not list_loads(conn, plan_code=str(plan["code"])):
        raise StateError(
            f"power plan {plan['code']} cannot be assessed: no loads to assess",
            code="power_plan_not_assessable",
        )
    with mutate(conn):
        conn.execute("UPDATE power_plans SET status = 'assessed' WHERE id = ?", (plan["id"],))
        audit.record(
            conn,
            actor,
            "power.plan_assess",
            "power_plan",
            int(plan["id"]),
            {"code": plan["code"], "as_of": day.isoformat(), "planner": plan["planner"]},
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
    """Approve an assessed plan through the readiness gate.

    The gate is exactly :func:`readiness` on ``as_of``: no
    blockers, or no approval. The approver (the actor unless named
    otherwise) must not be the planner -- the person who sized the
    supply does not sign it off.
    """
    actor = require_actor(actor)
    day = parse_date(as_of, "as_of")
    signer = clean_text(approver, "approver") if approver is not None else actor
    plan = _plan_record(conn, code)
    if plan["status"] == "approved":
        raise StateError(f"power plan {plan['code']} is already approved", code="no_change")
    if plan["status"] != "assessed":
        raise StateError(
            f"power plan {plan['code']} is {plan['status']};"
            " only an assessed plan can be approved",
            code="power_plan_not_assessed",
        )
    if signer.casefold() == str(plan["planner"]).casefold():
        raise StateError(
            f"approver {signer} is the planner of {plan['code']};"
            " approval needs a second person",
            code="approver_is_planner",
        )
    report = readiness(conn, str(plan["code"]), as_of=day.isoformat())
    if report["blockers"]:
        reasons = "; ".join(blocker["message"] for blocker in report["blockers"])
        raise StateError(
            f"power plan {plan['code']} is not ready to approve: {reasons}",
            code="power_plan_not_ready",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE power_plans SET status = 'approved', approved_by = ? WHERE id = ?",
            (signer, plan["id"]),
        )
        audit.record(
            conn,
            actor,
            "power.plan_approve",
            "power_plan",
            int(plan["id"]),
            {"code": plan["code"], "as_of": day.isoformat(), "approved_by": signer},
        )
    return get_plan(conn, code)


def retire_plan(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Retire a plan from any live state; retirement is terminal."""
    actor = require_actor(actor)
    plan = _plan_record(conn, code)
    if plan["status"] == "retired":
        raise StateError(f"power plan {plan['code']} is already retired", code="no_change")
    with mutate(conn):
        conn.execute(
            "UPDATE power_plans SET status = 'retired', approved_by = '' WHERE id = ?",
            (plan["id"],),
        )
        audit.record(
            conn,
            actor,
            "power.plan_retire",
            "power_plan",
            int(plan["id"]),
            {"code": plan["code"], "from": plan["status"]},
        )
    return get_plan(conn, code)


# -------------------------------------------------------------------- loads


def add_load(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_code: str,
    circuit_code: str,
    description: str,
    watts: int,
    pf_x100: int = 100,
    quantity: int = 1,
    priority: str = "important",
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Add one load to a draft or assessed plan, on one circuit.

    Overloading a breaker is not refused here -- the readiness
    gate judges the finished plan -- but the circuit's board and
    generator must not be retired, and a performance-tied load
    must belong to the plan's own production.
    """
    actor = require_actor(actor)
    load_code = clean_code(code, "load code")
    choice(priority, LOAD_PRIORITIES, "priority")
    bounded_int(watts, "watts", minimum=1, maximum=10_000_000)
    bounded_int(pf_x100, "pf_x100", minimum=10, maximum=100)
    bounded_int(quantity, "quantity", minimum=1, maximum=10_000)
    plan = _plan_record(conn, plan_code)
    _refuse_frozen_plan(plan, "loads")
    circuit = _circuit_record(conn, circuit_code)
    board = _board_record(conn, str(circuit["board_code"]))
    if board["status"] == "retired":
        raise StateError(f"board {board['code']} is retired", code="power_board_retired")
    if performance_id is not None:
        performance = _performance(conn, performance_id)
        if int(performance["production_id"]) != int(plan["production_id"]):
            raise ValidationError(
                f"performance #{performance_id} belongs to"
                f" {performance['production_code']}, not {plan['production_code']}",
                code="performance_plan_mismatch",
            )
    with mutate(conn):
        unique_code(conn, "power_loads", load_code, "power load", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_loads (code, plan_id, circuit_id, performance_id,"
            " description, watts, pf_x100, quantity, priority, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                load_code,
                plan["id"],
                circuit["id"],
                performance_id,
                clean_text(description, "description"),
                watts,
                pf_x100,
                quantity,
                priority,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.load_add",
            "power_load",
            int(cursor.lastrowid or 0),
            {
                "code": load_code,
                "plan": plan["code"],
                "circuit": circuit["code"],
                "watts": watts,
                "pf_x100": pf_x100,
                "quantity": quantity,
                "priority": priority,
            },
        )
    return _load_record(conn, load_code)


def list_loads(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    circuit_code: str | None = None,
    priority: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Loads by plan and code, with computed current and VA."""
    if priority is not None:
        choice(priority, LOAD_PRIORITIES, "priority")
    clauses: list[str] = []
    params: list[Any] = []
    if plan_code is not None:
        clauses.append("l.plan_id = ?")
        params.append(_plan_record(conn, plan_code)["id"])
    if circuit_code is not None:
        clauses.append("l.circuit_id = ?")
        params.append(_circuit_record(conn, circuit_code)["id"])
    if priority is not None:
        clauses.append("l.priority = ?")
        params.append(priority)
    if performance_id is not None:
        clauses.append("l.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT l.*, p.code AS plan_code, c.code AS circuit_code,"
        " c.phase AS phase, c.board_id AS board_id, b.code AS board_code,"
        " b.generator_id AS generator_id, g.code AS generator_code,"
        " pf.starts_at AS performance_starts_at"
        " FROM power_loads l JOIN power_plans p ON p.id = l.plan_id"
        " JOIN power_circuits c ON c.id = l.circuit_id"
        " JOIN power_boards b ON b.id = c.board_id"
        " LEFT JOIN power_generators g ON g.id = b.generator_id"
        f" LEFT JOIN performances pf ON pf.id = l.performance_id {where}"
        " ORDER BY p.code, c.code, l.code",
        params,
    ).fetchall()
    return [_load_view(dict(row)) for row in rows]


# -------------------------------------------------------------- inspections


def add_inspection(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str = "pat",
    tested_on: str,
    expires_on: str,
    result: str,
    tester: str,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one inspection of one generator, board or cable.

    The latest inspection per item governs readiness. A failing
    inspection drops every approved plan using the item at once.
    """
    actor = require_actor(actor)
    inspection_code = clean_code(code, "inspection code")
    choice(kind, INSPECTION_KINDS, "kind")
    choice(result, INSPECTION_RESULTS, "result")
    tested = parse_date(tested_on, "tested_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= tested:
        raise ValidationError("expires_on must be after tested_on", code="inspection_window")
    equip_kind, item = _resolve_equipment(
        conn, generator_code=generator_code, board_code=board_code, cable_code=cable_code
    )
    ids: dict[str, int | None] = {name: None for name in EQUIPMENT_KINDS}
    ids[equip_kind] = int(item["id"])
    with mutate(conn):
        unique_code(conn, "power_inspections", inspection_code, "inspection", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_inspections (code, generator_id, board_id,"
            " cable_id, kind, tested_on, expires_on, result, tester, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                inspection_code,
                ids["generator"],
                ids["board"],
                ids["cable"],
                kind,
                tested.isoformat(),
                expires.isoformat(),
                result,
                clean_text(tester, "tester"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        audit.record(
            conn,
            actor,
            "power.inspection_add",
            "power_inspection",
            int(cursor.lastrowid or 0),
            {
                "code": inspection_code,
                "equipment_kind": equip_kind,
                "equipment": item["code"],
                "kind": kind,
                "result": result,
            },
        )
        dropped: list[str] = []
        if result == "fail":
            dropped = _drop_plans_for_equipment(
                conn,
                actor,
                equip_kind,
                int(item["id"]),
                f"failing inspection {inspection_code}",
            )
    made = _inspection_record(conn, inspection_code)
    made["dropped_plans"] = dropped
    return made


def list_inspections(
    conn: sqlite3.Connection,
    *,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    result: str | None = None,
) -> list[dict[str, Any]]:
    """Inspections by equipment and date, optionally filtered."""
    if result is not None:
        choice(result, INSPECTION_RESULTS, "result")
    clauses: list[str] = []
    params: list[Any] = []
    for kind, code in (
        ("generator", generator_code),
        ("board", board_code),
        ("cable", cable_code),
    ):
        if code is not None:
            clauses.append(f"i.{kind}_id = ?")
            params.append(_record(conn, kind, code)["id"])
    if result is not None:
        clauses.append("i.result = ?")
        params.append(result)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.*, g.code AS generator_code, b.code AS board_code,"
        " cb.code AS cable_code FROM power_inspections i"
        " LEFT JOIN power_generators g ON g.id = i.generator_id"
        " LEFT JOIN power_boards b ON b.id = i.board_id"
        f" LEFT JOIN power_cables cb ON cb.id = i.cable_id {where}"
        " ORDER BY i.tested_on, i.id",
        params,
    ).fetchall()
    return [_equipment_view(dict(row)) for row in rows]


# ------------------------------------------------------------- earth / RCD


def add_test(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    board_code: str,
    kind: str,
    tested_on: str,
    expires_on: str,
    tester: str,
    rcd_trip_ms: int | None = None,
    rcd_trip_ma: int | None = None,
    earth_ohms_x100: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Record one earth or RCD test on a board; pass is computed.

    An RCD test needs trip time and trip current and no earth
    figure; an earth test needs the resistance and no RCD figures.
    A failing test drops every approved plan using the board.
    """
    actor = require_actor(actor)
    test_code = clean_code(code, "test code")
    choice(kind, TEST_KINDS, "kind")
    tested = parse_date(tested_on, "tested_on")
    expires = parse_date(expires_on, "expires_on")
    if expires <= tested:
        raise ValidationError("expires_on must be after tested_on", code="test_window")
    if kind == "rcd":
        if rcd_trip_ms is None or rcd_trip_ma is None or earth_ohms_x100 is not None:
            raise ValidationError(
                "an rcd test needs rcd_trip_ms and rcd_trip_ma only",
                code="test_fields",
            )
        bounded_int(rcd_trip_ms, "rcd_trip_ms", minimum=0, maximum=100_000)
        bounded_int(rcd_trip_ma, "rcd_trip_ma", minimum=0, maximum=100_000)
    else:
        if earth_ohms_x100 is None or rcd_trip_ms is not None or rcd_trip_ma is not None:
            raise ValidationError("an earth test needs earth_ohms_x100 only", code="test_fields")
        bounded_int(earth_ohms_x100, "earth_ohms_x100", minimum=0, maximum=100_000_000)
    board = _board_record(conn, board_code)
    with mutate(conn):
        unique_code(conn, "power_tests", test_code, "power test", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_tests (code, board_id, kind, tested_on,"
            " expires_on, rcd_trip_ms, rcd_trip_ma, earth_ohms_x100, tester,"
            " notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                test_code,
                board["id"],
                kind,
                tested.isoformat(),
                expires.isoformat(),
                rcd_trip_ms,
                rcd_trip_ma,
                earth_ohms_x100,
                clean_text(tester, "tester"),
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        made = _test_record(conn, test_code)
        audit.record(
            conn,
            actor,
            "power.test_add",
            "power_test",
            int(cursor.lastrowid or 0),
            {"code": test_code, "board": board["code"], "kind": kind, "passed": made["passed"]},
        )
        dropped: list[str] = []
        if not made["passed"]:
            dropped = _drop_plans_for_equipment(
                conn, actor, "board", int(board["id"]), f"failing {kind} test {test_code}"
            )
    result = _test_record(conn, test_code)
    result["dropped_plans"] = dropped
    return result


def list_tests(
    conn: sqlite3.Connection,
    *,
    board_code: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Earth/RCD tests by board and date, with computed verdicts."""
    if kind is not None:
        choice(kind, TEST_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    if board_code is not None:
        clauses.append("t.board_id = ?")
        params.append(_board_record(conn, board_code)["id"])
    if kind is not None:
        clauses.append("t.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT t.*, b.code AS board_code FROM power_tests t"
        f" JOIN power_boards b ON b.id = t.board_id {where}"
        " ORDER BY b.code, t.kind, t.tested_on, t.id",
        params,
    ).fetchall()
    return [_test_view(dict(row)) for row in rows]


def _latest_test(conn: sqlite3.Connection, board_id: int, kind: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT t.*, b.code AS board_code FROM power_tests t"
        " JOIN power_boards b ON b.id = t.board_id"
        " WHERE t.board_id = ? AND t.kind = ?"
        " ORDER BY t.tested_on DESC, t.id DESC LIMIT 1",
        (board_id, kind),
    ).fetchone()
    return _test_view(dict(row)) if row is not None else None


# --------------------------------------------------------------------- fuel


def add_fuel(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    generator_code: str,
    logged_on: str,
    litres_x10: int,
    cost_cents: int = 0,
    hours_run_x10: int = 0,
    performance_id: int | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Log one refuel; the generator's tank level rises by it.

    A refuel that would overfill a known tank is refused: either
    the litres or the tank size is wrong, and guessing helps
    nobody. ``hours_run_x10`` is the running time the fuel
    replaces, which is what makes the consumption rate honest.
    """
    actor = require_actor(actor)
    fuel_code = clean_code(code, "fuel code")
    logged = parse_date(logged_on, "logged_on")
    bounded_int(litres_x10, "litres_x10", minimum=1, maximum=10_000_000)
    bounded_int(hours_run_x10, "hours_run_x10", minimum=0, maximum=1_000_000)
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    generator = _generator_record(conn, generator_code)
    if generator["status"] == "retired":
        raise StateError(
            f"generator {generator['code']} is retired; no new fuel logs",
            code="power_generator_retired",
        )
    tank = int(generator["tank_litres_x10"])
    level = int(generator["fuel_litres_x10"]) + litres_x10
    if tank and level > tank:
        raise ValidationError(
            f"refuel of {litres_x10 / 10:.1f} L would take generator"
            f" {generator['code']} to {level / 10:.1f} L over its"
            f" {tank / 10:.1f} L tank",
            code="fuel_over_tank",
        )
    if performance_id is not None:
        _performance(conn, performance_id)
    with mutate(conn):
        unique_code(conn, "power_fuel", fuel_code, "fuel log", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_fuel (code, generator_id, performance_id,"
            " logged_on, litres_x10, cost_cents, hours_run_x10, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (
                fuel_code,
                generator["id"],
                performance_id,
                logged.isoformat(),
                litres_x10,
                cost_cents,
                hours_run_x10,
                clean_text(notes, "notes", max_length=1000, allow_empty=True),
            ),
        )
        conn.execute(
            "UPDATE power_generators SET fuel_litres_x10 = ? WHERE id = ?",
            (level, generator["id"]),
        )
        audit.record(
            conn,
            actor,
            "power.fuel_add",
            "power_fuel",
            int(cursor.lastrowid or 0),
            {
                "code": fuel_code,
                "generator": generator["code"],
                "litres_x10": litres_x10,
                "cost_cents": cost_cents,
                "fuel_level_x10": level,
            },
        )
    made = _fuel_record(conn, fuel_code)
    made["fuel_level_x10"] = level
    made["low_fuel"] = bool(tank) and _percent_bp(level, tank) < LOW_FUEL_BP
    return made


def list_fuel(
    conn: sqlite3.Connection,
    *,
    generator_code: str | None = None,
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Fuel logs by generator and date, with per-log burn rates."""
    clauses: list[str] = []
    params: list[Any] = []
    if generator_code is not None:
        clauses.append("f.generator_id = ?")
        params.append(_generator_record(conn, generator_code)["id"])
    if performance_id is not None:
        clauses.append("f.performance_id = ?")
        params.append(performance_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT f.*, g.code AS generator_code,"
        " pf.starts_at AS performance_starts_at FROM power_fuel f"
        " JOIN power_generators g ON g.id = f.generator_id"
        f" LEFT JOIN performances pf ON pf.id = f.performance_id {where}"
        " ORDER BY g.code, f.logged_on, f.id",
        params,
    ).fetchall()
    result: list[dict[str, Any]] = []
    for row in rows:
        view = dict(row)
        view["litres_per_hour_x100"] = consumption_litres_per_hour_x100(
            int(view["litres_x10"]), int(view["hours_run_x10"])
        )
        result.append(view)
    return result


def fuel_report(conn: sqlite3.Connection, *, generator_code: str | None = None) -> dict[str, Any]:
    """Fuel totals, burn rate and cost per performance, per generator.

    Cost per performance divides only performance-attributed fuel
    cost by the distinct performances it was attributed to, half
    up to whole cents; unattributed fuel still counts in totals.
    Retired generators are excluded unless named explicitly.
    """
    if generator_code is not None:
        generators = [get_generator(conn, generator_code)]
    else:
        generators = [g for g in list_generators(conn) if g["status"] != "retired"]
    entries: list[dict[str, Any]] = []
    for generator in generators:
        logs = list_fuel(conn, generator_code=str(generator["code"]))
        litres = sum(int(log["litres_x10"]) for log in logs)
        hours = sum(int(log["hours_run_x10"]) for log in logs)
        cost = sum(int(log["cost_cents"]) for log in logs)
        attributed = [log for log in logs if log["performance_id"] is not None]
        performances = {int(log["performance_id"]) for log in attributed}
        attributed_cost = sum(int(log["cost_cents"]) for log in attributed)
        entries.append(
            {
                "generator_code": generator["code"],
                "status": generator["status"],
                "fuel_type": generator["fuel_type"],
                "log_count": len(logs),
                "total_litres_x10": litres,
                "total_hours_run_x10": hours,
                "total_cost_cents": cost,
                "litres_per_hour_x100": consumption_litres_per_hour_x100(litres, hours),
                "cost_per_litre_cents": (_half_up(cost * 10 / litres) if litres else None),
                "performance_count": len(performances),
                "performance_fuel_cost_cents": attributed_cost,
                "cost_per_performance_cents": (
                    _half_up(attributed_cost / len(performances)) if performances else None
                ),
                "tank_litres_x10": generator["tank_litres_x10"],
                "fuel_litres_x10": generator["fuel_litres_x10"],
                "fuel_percent_bp": generator["fuel_percent_bp"],
                "low_fuel": generator["low_fuel"],
            }
        )
    return {
        "generators": entries,
        "generator_count": len(entries),
        "total_litres_x10": sum(int(e["total_litres_x10"]) for e in entries),
        "total_cost_cents": sum(int(e["total_cost_cents"]) for e in entries),
        "low_fuel_generators": [e["generator_code"] for e in entries if e["low_fuel"]],
        "low_fuel_count": sum(1 for e in entries if e["low_fuel"]),
    }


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
    nothing about this plan.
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
        unique_code(conn, "power_checks", check_code, "power check", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_checks (code, plan_id, performance_id, kind,"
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
            "power.check_add",
            "power_check",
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
        "SELECT k.*, p.code AS plan_code, pf.starts_at AS performance_starts_at,"
        " pr.code AS production_code FROM power_checks k"
        " JOIN power_plans p ON p.id = k.plan_id"
        " LEFT JOIN performances pf ON pf.id = k.performance_id"
        f" LEFT JOIN productions pr ON pr.id = pf.production_id {where}"
        " ORDER BY p.code, k.checked_at, k.id",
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


# ---------------------------------------------------------------- incidents


def _insert_incident(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    plan_id: int | None,
    generator_id: int | None,
    board_id: int | None,
    cable_id: int | None,
    reported_by: str,
    severity: str,
    description: str,
    notes: str = "",
) -> int:
    """Insert one incident and its audit row; call inside mutate."""
    cursor = conn.execute(
        "INSERT INTO power_incidents (code, plan_id, generator_id, board_id,"
        " cable_id, reported_by, severity, description, notes)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            code,
            plan_id,
            generator_id,
            board_id,
            cable_id,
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
        "power.incident_add",
        "power_incident",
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
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    notes: str = "",
) -> dict[str, Any]:
    """Report one incident against a plan and/or equipment.

    An incident attached to nothing proves nothing and blocks
    nothing, so at least one attachment is required. A critical
    incident drops every approved plan it touches -- its own
    plan, and any approved plan whose loads use its equipment.
    """
    actor = require_actor(actor)
    incident_code = clean_code(code, "incident code")
    choice(severity, INCIDENT_SEVERITIES, "severity")
    if plan_code is None and generator_code is None and board_code is None and cable_code is None:
        raise ValidationError(
            "an incident needs a plan, a generator, a board or a cable",
            code="incident_unattached",
        )
    plan = _plan_record(conn, plan_code) if plan_code is not None else None
    equipment: dict[str, dict[str, Any] | None] = {}
    for kind, equip_code in (
        ("generator", generator_code),
        ("board", board_code),
        ("cable", cable_code),
    ):
        equipment[kind] = _record(conn, kind, equip_code) if equip_code is not None else None
    with mutate(conn):
        unique_code(conn, "power_incidents", incident_code, "power incident", _EXISTS_CODES)
        _insert_incident(
            conn,
            actor,
            code=incident_code,
            plan_id=int(plan["id"]) if plan is not None else None,
            generator_id=(
                int(equipment["generator"]["id"]) if equipment["generator"] is not None else None
            ),
            board_id=int(equipment["board"]["id"]) if equipment["board"] is not None else None,
            cable_id=int(equipment["cable"]["id"]) if equipment["cable"] is not None else None,
            reported_by=clean_text(reported_by, "reported_by"),
            severity=severity,
            description=clean_text(description, "description", max_length=1000),
            notes=clean_text(notes, "notes", max_length=1000, allow_empty=True),
        )
        dropped: list[str] = []
        if severity == "critical":
            candidates: list[dict[str, Any]] = []
            if plan is not None:
                candidates.append(plan)
            for kind in EQUIPMENT_KINDS:
                item = equipment[kind]
                if item is not None:
                    for using in _plans_using_equipment(conn, kind, int(item["id"])):
                        if all(int(using["id"]) != int(other["id"]) for other in candidates):
                            candidates.append(using)
            for candidate in candidates:
                if _drop_approved_plan(
                    conn, actor, candidate, f"critical incident {incident_code}"
                ):
                    dropped.append(str(candidate["code"]))
    made = _incident_record(conn, incident_code)
    made["dropped_plans"] = dropped
    return made


def list_incidents(
    conn: sqlite3.Connection,
    *,
    plan_code: str | None = None,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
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
    for kind, code in (
        ("generator", generator_code),
        ("board", board_code),
        ("cable", cable_code),
    ):
        if code is not None:
            clauses.append(f"i.{kind}_id = ?")
            params.append(_record(conn, kind, code)["id"])
    if status is not None:
        clauses.append("i.status = ?")
        params.append(status)
    if severity is not None:
        clauses.append("i.severity = ?")
        params.append(severity)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT i.*, p.code AS plan_code, g.code AS generator_code,"
        " b.code AS board_code, cb.code AS cable_code"
        " FROM power_incidents i"
        " LEFT JOIN power_plans p ON p.id = i.plan_id"
        " LEFT JOIN power_generators g ON g.id = i.generator_id"
        " LEFT JOIN power_boards b ON b.id = i.board_id"
        f" LEFT JOIN power_cables cb ON cb.id = i.cable_id {where}"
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
            f"power incident {incident['code']} is already under review", code="no_change"
        )
    if incident["status"] == "resolved":
        raise StateError(
            f"power incident {incident['code']} is resolved",
            code="power_incident_resolved",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE power_incidents SET status = 'under_review' WHERE id = ?",
            (incident["id"],),
        )
        audit.record(
            conn,
            actor,
            "power.incident_review",
            "power_incident",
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
        raise StateError(f"power incident {incident['code']} is already resolved", code="no_change")
    if resolver.casefold() == str(incident["reported_by"]).casefold():
        raise StateError(
            f"resolver {resolver} reported {incident['code']};" " resolution needs a second person",
            code="resolver_is_reporter",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE power_incidents SET status = 'resolved', resolution = ?,"
            " resolved_by = ? WHERE id = ?",
            (clean_text(resolution, "resolution", max_length=1000), resolver, incident["id"]),
        )
        audit.record(
            conn,
            actor,
            "power.incident_resolve",
            "power_incident",
            int(incident["id"]),
            {"code": incident["code"], "resolved_by": resolver},
        )
    return _incident_record(conn, code)


def _open_incidents_for_plan(
    conn: sqlite3.Connection, plan: dict[str, Any], loads: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Open incidents on the plan or on equipment its loads use."""
    generator_ids = {int(load["generator_id"]) for load in loads if load["generator_id"]}
    board_ids = {int(load["board_id"]) for load in loads}
    circuit_ids = {int(load["circuit_id"]) for load in loads}
    cable_ids: set[int] = set()
    if circuit_ids:
        marks = ", ".join("?" for _ in circuit_ids)
        rows = conn.execute(
            f"SELECT DISTINCT cable_id FROM power_circuits WHERE id IN ({marks})"
            " AND cable_id IS NOT NULL",
            sorted(circuit_ids),
        ).fetchall()
        cable_ids = {int(row["cable_id"]) for row in rows}
    found: dict[str, dict[str, Any]] = {}
    for incident in list_incidents(conn, status=None):
        if incident["status"] not in OPEN_INCIDENT_STATUSES:
            continue
        touches = (
            incident["plan_id"] == plan["id"]
            or incident["generator_id"] in generator_ids
            or incident["board_id"] in board_ids
            or incident["cable_id"] in cable_ids
        )
        if touches:
            found[str(incident["code"])] = incident
    return [found[code] for code in sorted(found)]


# -------------------------------------------------------------- maintenance


def add_maintenance(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    kind: str,
    scheduled_on: str,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    cost_cents: int = 0,
    technician: str = "",
    notes: str = "",
) -> dict[str, Any]:
    """Schedule maintenance on one item; the cost is an estimate."""
    actor = require_actor(actor)
    maintenance_code = clean_code(code, "maintenance code")
    choice(kind, MAINTENANCE_KINDS, "kind")
    scheduled = parse_date(scheduled_on, "scheduled_on")
    bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    equip_kind, item = _resolve_equipment(
        conn, generator_code=generator_code, board_code=board_code, cable_code=cable_code
    )
    if item["status"] == "retired":
        raise StateError(
            f"{_LABELS[equip_kind]} {item['code']} is retired; no new maintenance",
            code=f"power_{equip_kind}_retired",
        )
    ids: dict[str, int | None] = {name: None for name in EQUIPMENT_KINDS}
    ids[equip_kind] = int(item["id"])
    with mutate(conn):
        unique_code(conn, "power_maintenance", maintenance_code, "power maintenance", _EXISTS_CODES)
        cursor = conn.execute(
            "INSERT INTO power_maintenance (code, generator_id, board_id,"
            " cable_id, kind, scheduled_on, cost_cents, technician, notes)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                maintenance_code,
                ids["generator"],
                ids["board"],
                ids["cable"],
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
            "power.maintenance_add",
            "power_maintenance",
            int(cursor.lastrowid or 0),
            {
                "code": maintenance_code,
                "equipment_kind": equip_kind,
                "equipment": item["code"],
                "kind": kind,
            },
        )
    return _maintenance_record(conn, maintenance_code)


def list_maintenance(
    conn: sqlite3.Connection,
    *,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    status: str | None = None,
    kind: str | None = None,
) -> list[dict[str, Any]]:
    """Maintenance by equipment, schedule and code, filtered."""
    if status is not None:
        choice(status, MAINTENANCE_STATUSES, "status")
    if kind is not None:
        choice(kind, MAINTENANCE_KINDS, "kind")
    clauses: list[str] = []
    params: list[Any] = []
    for equip_kind, code in (
        ("generator", generator_code),
        ("board", board_code),
        ("cable", cable_code),
    ):
        if code is not None:
            clauses.append(f"m.{equip_kind}_id = ?")
            params.append(_record(conn, equip_kind, code)["id"])
    if status is not None:
        clauses.append("m.status = ?")
        params.append(status)
    if kind is not None:
        clauses.append("m.kind = ?")
        params.append(kind)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT m.*, g.code AS generator_code, g.status AS generator_status,"
        " b.code AS board_code, b.status AS board_status,"
        " cb.code AS cable_code, cb.status AS cable_status"
        " FROM power_maintenance m"
        " LEFT JOIN power_generators g ON g.id = m.generator_id"
        " LEFT JOIN power_boards b ON b.id = m.board_id"
        f" LEFT JOIN power_cables cb ON cb.id = m.cable_id {where}"
        " ORDER BY m.scheduled_on, m.code",
        params,
    ).fetchall()
    return [_equipment_view(dict(row)) for row in rows]


def _release_equipment_if_idle(conn: sqlite3.Connection, kind: str, equipment_id: int) -> bool:
    """Return a maintenance item to active when no job is running.

    Call inside mutate, after the finishing job has left
    ``in_progress``. A retired item is never revived.
    """
    item = conn.execute(
        f"SELECT status FROM {_TABLES[kind]} WHERE id = ?", (equipment_id,)
    ).fetchone()
    if item is None or item["status"] != "maintenance":
        return False
    running = conn.execute(
        f"SELECT id FROM power_maintenance WHERE {kind}_id = ?" " AND status = 'in_progress'",
        (equipment_id,),
    ).fetchone()
    if running is not None:
        return False
    conn.execute(f"UPDATE {_TABLES[kind]} SET status = 'active' WHERE id = ?", (equipment_id,))
    return True


def _job_equipment(job: dict[str, Any]) -> tuple[str, int]:
    kind = str(job["equipment_kind"])
    return kind, int(job[f"{kind}_id"])


def start_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Start scheduled maintenance.

    Starting a service or repair takes an active item into
    ``maintenance``: it leaves the hire pool and blocks any plan
    using it until the work finishes. Inspection and load-bank
    testing are bench work that does not change the item's status.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] != "scheduled":
        raise StateError(
            f"power maintenance {job['code']} is {job['status']};" " only scheduled work can start",
            code="power_maintenance_not_scheduled",
        )
    kind, equipment_id = _job_equipment(job)
    if job["equipment_status"] == "retired":
        raise StateError(
            f"{_LABELS[kind]} {job['equipment_code']} is retired",
            code=f"power_{kind}_retired",
        )
    with mutate(conn):
        conn.execute(
            "UPDATE power_maintenance SET status = 'in_progress' WHERE id = ?", (job["id"],)
        )
        item_down = False
        if job["kind"] in EQUIPMENT_DOWN_KINDS and job["equipment_status"] == "active":
            conn.execute(
                f"UPDATE {_TABLES[kind]} SET status = 'maintenance' WHERE id = ?",
                (equipment_id,),
            )
            item_down = True
        audit.record(
            conn,
            actor,
            "power.maintenance_start",
            "power_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "equipment": job["equipment_code"],
                "equipment_down": item_down,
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
    in-progress job on a maintenance item finishes, the item
    returns to ``active``.
    """
    actor = require_actor(actor)
    completed = parse_date(completed_on, "completed_on")
    if cost_cents is not None:
        bounded_cents(cost_cents, "cost_cents", maximum=MAX_VALUE_CENTS)
    job = _maintenance_record(conn, code)
    if job["status"] != "in_progress":
        raise StateError(
            f"power maintenance {job['code']} is {job['status']};"
            " only in-progress work can complete",
            code="power_maintenance_not_in_progress",
        )
    if completed < parse_date(str(job["scheduled_on"])):
        raise ValidationError(
            f"completed_on {completed.isoformat()} is before scheduled_on"
            f" {job['scheduled_on']}",
            code="maintenance_completed_early",
        )
    final_cost = int(job["cost_cents"]) if cost_cents is None else cost_cents
    kind, equipment_id = _job_equipment(job)
    with mutate(conn):
        conn.execute(
            "UPDATE power_maintenance SET status = 'done', completed_on = ?,"
            " cost_cents = ? WHERE id = ?",
            (completed.isoformat(), final_cost, job["id"]),
        )
        released = _release_equipment_if_idle(conn, kind, equipment_id)
        audit.record(
            conn,
            actor,
            "power.maintenance_complete",
            "power_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "equipment": job["equipment_code"],
                "completed_on": completed.isoformat(),
                "cost_cents": final_cost,
                "equipment_released": released,
            },
        )
    return _maintenance_record(conn, code)


def cancel_maintenance(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel scheduled or in-progress maintenance.

    Cancelling the last in-progress job on a maintenance item
    returns it to ``active``, exactly as completing would: the
    item is down because work is running, not as a punishment.
    """
    actor = require_actor(actor)
    job = _maintenance_record(conn, code)
    if job["status"] not in ("scheduled", "in_progress"):
        raise StateError(
            f"power maintenance {job['code']} is {job['status']} and cannot be cancelled",
            code="power_maintenance_not_cancellable",
        )
    kind, equipment_id = _job_equipment(job)
    with mutate(conn):
        conn.execute("UPDATE power_maintenance SET status = 'cancelled' WHERE id = ?", (job["id"],))
        released = _release_equipment_if_idle(conn, kind, equipment_id)
        audit.record(
            conn,
            actor,
            "power.maintenance_cancel",
            "power_maintenance",
            int(job["id"]),
            {
                "code": job["code"],
                "equipment": job["equipment_code"],
                "equipment_released": released,
            },
        )
    return _maintenance_record(conn, code)


# -------------------------------------------------------------------- hires


def add_hire(
    conn: sqlite3.Connection,
    actor: str,
    *,
    code: str,
    hirer: str,
    starts_on: str,
    ends_on: str,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    fee_cents: int = 0,
    deposit_cents: int = 0,
    condition_out: str = "good",
    notes: str = "",
) -> dict[str, Any]:
    """Book one item out to a hirer for an inclusive date window.

    The item must be active, and no live (booked or out) hire of
    the same item may overlap the window -- sharing a boundary
    day is an overlap, because the item cannot be in two places.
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
    equip_kind, item = _resolve_equipment(
        conn, generator_code=generator_code, board_code=board_code, cable_code=cable_code
    )
    if item["status"] != "active":
        raise StateError(
            f"{_LABELS[equip_kind]} {item['code']} is {item['status']};"
            " hires need an active item",
            code=f"power_{equip_kind}_not_active",
        )
    ids: dict[str, int | None] = {name: None for name in EQUIPMENT_KINDS}
    ids[equip_kind] = int(item["id"])
    with mutate(conn):
        unique_code(conn, "power_hires", hire_code, "power hire", _EXISTS_CODES)
        clash = conn.execute(
            "SELECT code, starts_on, ends_on FROM power_hires"
            f" WHERE {equip_kind}_id = ? AND status IN ('booked', 'out')"
            " AND starts_on <= ? AND ends_on >= ? ORDER BY starts_on, code",
            (item["id"], ends.isoformat(), starts.isoformat()),
        ).fetchone()
        if clash is not None:
            raise ConflictError(
                f"{_LABELS[equip_kind]} {item['code']} is already hired"
                f" {clash['starts_on']} to {clash['ends_on']} ({clash['code']})",
                code="power_hire_overlap",
            )
        cursor = conn.execute(
            "INSERT INTO power_hires (code, generator_id, board_id, cable_id,"
            " hirer, starts_on, ends_on, fee_cents, deposit_cents,"
            " condition_out, notes) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                hire_code,
                ids["generator"],
                ids["board"],
                ids["cable"],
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
            "power.hire_add",
            "power_hire",
            int(cursor.lastrowid or 0),
            {
                "code": hire_code,
                "equipment_kind": equip_kind,
                "equipment": item["code"],
                "fee_cents": fee_cents,
            },
        )
    return _hire_record(conn, hire_code)


def list_hires(
    conn: sqlite3.Connection,
    *,
    generator_code: str | None = None,
    board_code: str | None = None,
    cable_code: str | None = None,
    status: str | None = None,
) -> list[dict[str, Any]]:
    """Hires by equipment, start date and code, optionally filtered."""
    if status is not None:
        choice(status, HIRE_STATUSES, "status")
    clauses: list[str] = []
    params: list[Any] = []
    for equip_kind, code in (
        ("generator", generator_code),
        ("board", board_code),
        ("cable", cable_code),
    ):
        if code is not None:
            clauses.append(f"h.{equip_kind}_id = ?")
            params.append(_record(conn, equip_kind, code)["id"])
    if status is not None:
        clauses.append("h.status = ?")
        params.append(status)
    if status is not None:
        clauses.append("h.status = ?")
        params.append(status)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        "SELECT h.*, g.code AS generator_code, g.status AS generator_status,"
        " b.code AS board_code, b.status AS board_status,"
        " cb.code AS cable_code, cb.status AS cable_status"
        " FROM power_hires h"
        " LEFT JOIN power_generators g ON g.id = h.generator_id"
        " LEFT JOIN power_boards b ON b.id = h.board_id"
        f" LEFT JOIN power_cables cb ON cb.id = h.cable_id {where}"
        " ORDER BY h.starts_on, h.code",
        params,
    ).fetchall()
    return [_equipment_view(dict(row)) for row in rows]


def hire_out(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Send a booked item out; it must still be active to leave."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"power hire {hire['code']} is {hire['status']}; only a booked hire can go out",
            code="power_hire_not_booked",
        )
    if hire["equipment_status"] != "active":
        raise StateError(
            f"{_LABELS[str(hire['equipment_kind'])]} {hire['equipment_code']}"
            f" is {hire['equipment_status']}; it cannot go out",
            code=f"power_{hire['equipment_kind']}_not_active",
        )
    with mutate(conn):
        conn.execute("UPDATE power_hires SET status = 'out' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "power.hire_out",
            "power_hire",
            int(hire["id"]),
            {"code": hire["code"], "equipment": hire["equipment_code"]},
        )
    return _hire_record(conn, code)


def _auto_incident_code(conn: sqlite3.Connection, hire_code: str) -> str:
    base = f"INC-{hire_code}"[:32].rstrip("-_")
    candidate = base
    suffix = 2
    while conn.execute("SELECT id FROM power_incidents WHERE code = ?", (candidate,)).fetchone():
        tail = f"-{suffix}"
        candidate = base[: 32 - len(tail)] + tail
        suffix += 1
    return candidate


def hire_return(
    conn: sqlite3.Connection, actor: str, code: str, *, condition_in: str
) -> dict[str, Any]:
    """Take an item back from hire, recording its condition.

    A damaged return auto-files a medium incident in the actor's
    name and sends the item to maintenance: it does not go back
    into the plan or hire pool until somebody has looked at it.
    """
    actor = require_actor(actor)
    choice(condition_in, HIRE_CONDITIONS, "condition_in")
    hire = _hire_record(conn, code)
    if hire["status"] != "out":
        raise StateError(
            f"power hire {hire['code']} is {hire['status']}; only an out hire can return",
            code="power_hire_not_out",
        )
    kind = str(hire["equipment_kind"])
    equipment_id = int(hire[f"{kind}_id"])
    with mutate(conn):
        conn.execute(
            "UPDATE power_hires SET status = 'returned', condition_in = ? WHERE id = ?",
            (condition_in, hire["id"]),
        )
        incident_code: str | None = None
        if condition_in == "damaged":
            incident_code = _auto_incident_code(conn, str(hire["code"]))
            ids: dict[str, int | None] = {name: None for name in EQUIPMENT_KINDS}
            ids[kind] = equipment_id
            _insert_incident(
                conn,
                actor,
                code=incident_code,
                plan_id=None,
                generator_id=ids["generator"],
                board_id=ids["board"],
                cable_id=ids["cable"],
                reported_by=actor,
                severity="medium",
                description=(
                    f"{_LABELS[kind].capitalize()} {hire['equipment_code']}"
                    f" returned damaged from hire {hire['code']} ({hire['hirer']})"
                ),
            )
            if hire["equipment_status"] == "active":
                conn.execute(
                    f"UPDATE {_TABLES[kind]} SET status = 'maintenance' WHERE id = ?",
                    (equipment_id,),
                )
        audit.record(
            conn,
            actor,
            "power.hire_return",
            "power_hire",
            int(hire["id"]),
            {
                "code": hire["code"],
                "equipment": hire["equipment_code"],
                "condition_in": condition_in,
                "incident": incident_code,
            },
        )
    made = _hire_record(conn, code)
    made["incident_code"] = incident_code
    return made


def hire_cancel(conn: sqlite3.Connection, actor: str, code: str) -> dict[str, Any]:
    """Cancel a booked hire; an item already out must come back."""
    actor = require_actor(actor)
    hire = _hire_record(conn, code)
    if hire["status"] != "booked":
        raise StateError(
            f"power hire {hire['code']} is {hire['status']}; only a booked hire can cancel",
            code="power_hire_not_booked",
        )
    with mutate(conn):
        conn.execute("UPDATE power_hires SET status = 'cancelled' WHERE id = ?", (hire["id"],))
        audit.record(
            conn,
            actor,
            "power.hire_cancel",
            "power_hire",
            int(hire["id"]),
            {"code": hire["code"], "equipment": hire["equipment_code"]},
        )
    return _hire_record(conn, code)


# ------------------------------------------------------------------ reports


def _counted_loads(
    conn: sqlite3.Connection,
    plan: dict[str, Any],
    performance_id: int | None = None,
) -> list[dict[str, Any]]:
    """Loads that spend capacity alongside ``plan``.

    This plan's loads plus every other approved plan's loads:
    approval is a promise of capacity, so two approved plans
    cannot each spend the same breaker, board or generator. With
    ``performance_id``, only loads tied to no performance or to
    that performance count.
    """
    rows = conn.execute(
        "SELECT l.*, p.code AS plan_code, c.code AS circuit_code,"
        " c.phase AS phase, c.board_id AS board_id, b.code AS board_code,"
        " b.generator_id AS generator_id, g.code AS generator_code,"
        " pf.starts_at AS performance_starts_at"
        " FROM power_loads l JOIN power_plans p ON p.id = l.plan_id"
        " JOIN power_circuits c ON c.id = l.circuit_id"
        " JOIN power_boards b ON b.id = c.board_id"
        " LEFT JOIN power_generators g ON g.id = b.generator_id"
        " LEFT JOIN performances pf ON pf.id = l.performance_id"
        " WHERE l.plan_id = ? OR p.status = 'approved'"
        " ORDER BY p.code, c.code, l.code",
        (plan["id"],),
    ).fetchall()
    loads = [_load_view(dict(row)) for row in rows]
    if performance_id is not None:
        loads = [
            load
            for load in loads
            if load["performance_id"] is None or int(load["performance_id"]) == performance_id
        ]
    return loads


def _phase_amps(loads: list[dict[str, Any]]) -> dict[str, int]:
    """Per-phase current in amps_x100; three-phase loads feed all."""
    phases = {phase: 0 for phase in SINGLE_PHASES}
    for load in loads:
        if load["phase"] == "three_phase":
            for phase in SINGLE_PHASES:
                phases[phase] += int(load["amps_x100"])
        else:
            phases[str(load["phase"])] += int(load["amps_x100"])
    return phases


def _equipment_used(
    conn: sqlite3.Connection, loads: list[dict[str, Any]]
) -> dict[str, dict[int, dict[str, Any]]]:
    """Generators, boards and cables a load set touches, by id."""
    used: dict[str, dict[int, dict[str, Any]]] = {kind: {} for kind in EQUIPMENT_KINDS}
    for load in loads:
        if load["generator_id"] is not None and int(load["generator_id"]) not in used["generator"]:
            used["generator"][int(load["generator_id"])] = _generator_record(
                conn, str(load["generator_code"])
            )
        if int(load["board_id"]) not in used["board"]:
            used["board"][int(load["board_id"])] = _board_record(conn, str(load["board_code"]))
    circuit_ids = {int(load["circuit_id"]) for load in loads}
    for circuit_id in sorted(circuit_ids):
        row = conn.execute(
            "SELECT cb.code AS cable_code FROM power_circuits c"
            " JOIN power_cables cb ON cb.id = c.cable_id WHERE c.id = ?",
            (circuit_id,),
        ).fetchone()
        if row is not None:
            cable = _cable_record(conn, str(row["cable_code"]))
            used["cable"][int(cable["id"])] = cable
    return used


def _inspection_gate(
    conn: sqlite3.Connection,
    kind: str,
    item: dict[str, Any],
    day: date,
    blockers: list[dict[str, str]],
    warnings: list[dict[str, str]],
) -> dict[str, Any]:
    """Judge the latest inspection of one item; return its summary."""
    label = f"{_LABELS[kind]} {item['code']}"
    latest = _latest_inspection(conn, kind, int(item["id"]))
    summary: dict[str, Any] = {
        "equipment_kind": kind,
        "equipment_code": item["code"],
        "inspection_code": latest["code"] if latest is not None else None,
        "inspection_result": latest["result"] if latest is not None else None,
        "inspection_expires_on": latest["expires_on"] if latest is not None else None,
    }
    if latest is None:
        blockers.append(
            {"code": "inspection_missing", "message": f"{label}: no inspection on record"}
        )
    elif latest["result"] != "pass":
        blockers.append(
            {
                "code": "inspection_failing",
                "message": f"{label}: latest inspection {latest['code']} failed",
            }
        )
    elif parse_date(str(latest["expires_on"])) < day:
        blockers.append(
            {
                "code": "inspection_expired",
                "message": (
                    f"{label}: inspection {latest['code']} expired" f" {latest['expires_on']}"
                ),
            }
        )
    elif (parse_date(str(latest["expires_on"])) - day).days <= WARNING_WINDOW_DAYS:
        warnings.append(
            {
                "code": "inspection_expiring",
                "message": (
                    f"{label}: inspection {latest['code']} expires" f" {latest['expires_on']}"
                ),
            }
        )
    return summary


def readiness(conn: sqlite3.Connection, code: str, *, as_of: str) -> dict[str, Any]:
    """Approval gate for one plan on ``as_of``: blockers and warnings.

    Blockers: the plan retired or still in draft, no loads, a
    circuit over its breaker, a board phase over its rating, a
    generator demand over its usable (reserve-kept) rating, phase
    imbalance over 20% on a board or generator, a circuit over
    its cable's rating or over 5% voltage drop, equipment not
    active or out on hire that day, a missing/failing/expired
    latest inspection on equipment in use, a missing/failing/
    expired latest earth or RCD test on a board in use, an empty
    fuel tank, and open incidents on the plan or its equipment.
    Warnings never block: loading over 80% of a breaker, board
    phase or cable rating, generator demand over 90% of usable,
    imbalance over 10%, voltage drop over 3%, a circuit with no
    cable recorded, inspections or tests expiring inside 30
    days, low fuel, and loads under 0.80 power factor. Loading
    counts this plan plus every other approved plan. Approval
    enforces exactly this gate.
    """
    return _readiness(conn, code, as_of=as_of, performance_id=None)


def _readiness(
    conn: sqlite3.Connection,
    code: str,
    *,
    as_of: str,
    performance_id: int | None,
) -> dict[str, Any]:
    day = parse_date(as_of, "as_of")
    plan = _plan_record(conn, code)
    own = [
        load
        for load in list_loads(conn, plan_code=str(plan["code"]))
        if performance_id is None
        or load["performance_id"] is None
        or int(load["performance_id"]) == performance_id
    ]
    counted = _counted_loads(conn, plan, performance_id)
    blockers: list[dict[str, str]] = []
    warnings: list[dict[str, str]] = []
    if plan["status"] == "retired":
        blockers.append({"code": "plan_retired", "message": "plan is retired"})
    elif plan["status"] == "draft":
        blockers.append({"code": "plan_not_assessed", "message": "plan has not been assessed"})
    if not own:
        blockers.append({"code": "no_loads", "message": "no loads"})
    for load in own:
        if int(load["pf_x100"]) < LOW_PF_X100:
            warnings.append(
                {
                    "code": "load_low_power_factor",
                    "message": (
                        f"load {load['code']}: power factor"
                        f" {int(load['pf_x100']) / 100:.2f} under 0.80"
                    ),
                }
            )
    # Circuits the plan uses, judged on counted loading.
    circuit_reports: list[dict[str, Any]] = []
    seen_circuits = sorted({str(load["circuit_code"]) for load in own})
    for circuit_code in seen_circuits:
        circuit = _circuit_record(conn, circuit_code)
        loads = [load for load in counted if int(load["circuit_id"]) == int(circuit["id"])]
        amps = sum(int(load["amps_x100"]) for load in loads)
        breaker_x100 = int(circuit["breaker_amps"]) * 100
        label = f"circuit {circuit['code']} ({circuit['phase']})"
        if amps > breaker_x100:
            blockers.append(
                {
                    "code": "circuit_overloaded",
                    "message": (
                        f"{label}: {amps / 100:.2f} A over breaker" f" {circuit['breaker_amps']} A"
                    ),
                }
            )
        elif _percent_bp(amps, breaker_x100) > CIRCUIT_WARNING_BP:
            warnings.append(
                {
                    "code": "circuit_near_breaker",
                    "message": (
                        f"{label}: {amps / 100:.2f} A over 80% of breaker"
                        f" {circuit['breaker_amps']} A"
                    ),
                }
            )
        drop_bp: int | None = None
        cable_rating: int | None = None
        if circuit["cable_id"] is None:
            warnings.append(
                {
                    "code": "circuit_no_cable",
                    "message": f"{label}: no cable run recorded",
                }
            )
        else:
            cable = _cable_record(conn, str(circuit["cable_code"]))
            cable_rating = cable_rating_amps(int(cable["cross_section_mm2_x10"]))
            if amps > cable_rating * 100:
                blockers.append(
                    {
                        "code": "cable_overloaded",
                        "message": (
                            f"{label}: {amps / 100:.2f} A over cable"
                            f" {cable['code']} rating {cable_rating} A"
                        ),
                    }
                )
            elif _percent_bp(amps, cable_rating * 100) > CIRCUIT_WARNING_BP:
                warnings.append(
                    {
                        "code": "cable_near_rating",
                        "message": (
                            f"{label}: {amps / 100:.2f} A over 80% of cable"
                            f" {cable['code']} rating {cable_rating} A"
                        ),
                    }
                )
            drop_bp = voltage_drop_bp(
                int(cable["length_m_x10"]),
                int(cable["cross_section_mm2_x10"]),
                amps,
                str(circuit["phase"]),
            )
            if drop_bp > VOLTAGE_DROP_BLOCKER_BP:
                blockers.append(
                    {
                        "code": "voltage_drop_over",
                        "message": (
                            f"{label}: voltage drop {drop_bp / 100:.2f}% over 5%"
                            f" on cable {cable['code']}"
                        ),
                    }
                )
            elif drop_bp > VOLTAGE_DROP_WARNING_BP:
                warnings.append(
                    {
                        "code": "voltage_drop_near",
                        "message": (
                            f"{label}: voltage drop {drop_bp / 100:.2f}% over 3%"
                            f" on cable {cable['code']}"
                        ),
                    }
                )
        circuit_reports.append(
            {
                "circuit_code": circuit["code"],
                "board_code": circuit["board_code"],
                "phase": circuit["phase"],
                "breaker_amps": circuit["breaker_amps"],
                "amps_x100": amps,
                "load_percent_bp": _percent_bp(amps, breaker_x100),
                "cable_code": circuit["cable_code"],
                "cable_rating_amps": cable_rating,
                "voltage_drop_bp": drop_bp,
                "va": sum(int(load["va"]) for load in loads),
            }
        )
    used = _equipment_used(conn, own)
    # Boards: per-phase rating, imbalance, earth/RCD tests.
    board_reports: list[dict[str, Any]] = []
    for board in sorted(used["board"].values(), key=lambda item: str(item["code"])):
        loads = [load for load in counted if int(load["board_id"]) == int(board["id"])]
        phases = _phase_amps(loads)
        imbalance = phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"])
        rating_x100 = int(board["rating_amps"]) * 100
        for phase in SINGLE_PHASES:
            if phases[phase] > rating_x100:
                blockers.append(
                    {
                        "code": "board_overloaded",
                        "message": (
                            f"board {board['code']} {phase}:"
                            f" {phases[phase] / 100:.2f} A over rating"
                            f" {board['rating_amps']} A"
                        ),
                    }
                )
            elif _percent_bp(phases[phase], rating_x100) > CIRCUIT_WARNING_BP:
                warnings.append(
                    {
                        "code": "board_near_rating",
                        "message": (
                            f"board {board['code']} {phase}:"
                            f" {phases[phase] / 100:.2f} A over 80% of rating"
                            f" {board['rating_amps']} A"
                        ),
                    }
                )
        if imbalance > IMBALANCE_BLOCKER_BP:
            blockers.append(
                {
                    "code": "phase_imbalance_over",
                    "message": (
                        f"board {board['code']}: phase imbalance"
                        f" {imbalance / 100:.2f}% over 20%"
                    ),
                }
            )
        elif imbalance > IMBALANCE_WARNING_BP:
            warnings.append(
                {
                    "code": "phase_imbalance_near",
                    "message": (
                        f"board {board['code']}: phase imbalance"
                        f" {imbalance / 100:.2f}% over 10%"
                    ),
                }
            )
        test_summaries: dict[str, Any] = {}
        for test_kind in TEST_KINDS:
            latest = _latest_test(conn, int(board["id"]), test_kind)
            test_summaries[test_kind] = {
                "code": latest["code"] if latest is not None else None,
                "passed": latest["passed"] if latest is not None else None,
                "expires_on": latest["expires_on"] if latest is not None else None,
            }
            if latest is None:
                blockers.append(
                    {
                        "code": f"{test_kind}_test_missing",
                        "message": f"board {board['code']}: no {test_kind} test on record",
                    }
                )
            elif not latest["passed"]:
                blockers.append(
                    {
                        "code": f"{test_kind}_test_failing",
                        "message": (
                            f"board {board['code']}: latest {test_kind} test"
                            f" {latest['code']} fails the house limit"
                        ),
                    }
                )
            elif parse_date(str(latest["expires_on"])) < day:
                blockers.append(
                    {
                        "code": f"{test_kind}_test_expired",
                        "message": (
                            f"board {board['code']}: {test_kind} test"
                            f" {latest['code']} expired {latest['expires_on']}"
                        ),
                    }
                )
            elif (parse_date(str(latest["expires_on"])) - day).days <= WARNING_WINDOW_DAYS:
                warnings.append(
                    {
                        "code": f"{test_kind}_test_expiring",
                        "message": (
                            f"board {board['code']}: {test_kind} test"
                            f" {latest['code']} expires {latest['expires_on']}"
                        ),
                    }
                )
        board_reports.append(
            {
                "board_code": board["code"],
                "generator_code": board["generator_code"],
                "rating_amps": board["rating_amps"],
                "phase_amps_x100": phases,
                "imbalance_bp": imbalance,
                "va": sum(int(load["va"]) for load in loads),
                "tests": test_summaries,
            }
        )
    # Generators: usable rating after reserve, imbalance, fuel.
    generator_reports: list[dict[str, Any]] = []
    for generator in sorted(used["generator"].values(), key=lambda item: str(item["code"])):
        loads = [
            load
            for load in counted
            if load["generator_id"] is not None
            and int(load["generator_id"]) == int(generator["id"])
        ]
        demand_va = sum(int(load["va"]) for load in loads)
        usable = generator_usable_va(int(generator["kva_x10"]), int(generator["reserve_percent"]))
        phases = _phase_amps(loads)
        imbalance = phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"])
        if demand_va > usable:
            blockers.append(
                {
                    "code": "generator_overloaded",
                    "message": (
                        f"generator {generator['code']}: demand"
                        f" {demand_va / 1000:.2f} kVA over usable"
                        f" {usable / 1000:.2f} kVA ({generator['kva_x10'] / 10:.1f} kVA"
                        f" less {generator['reserve_percent']}% reserve)"
                    ),
                }
            )
        elif _percent_bp(demand_va, usable) > 9000:
            warnings.append(
                {
                    "code": "generator_near_usable",
                    "message": (
                        f"generator {generator['code']}: demand"
                        f" {demand_va / 1000:.2f} kVA over 90% of usable"
                        f" {usable / 1000:.2f} kVA"
                    ),
                }
            )
        if imbalance > IMBALANCE_BLOCKER_BP:
            blockers.append(
                {
                    "code": "generator_phase_imbalance_over",
                    "message": (
                        f"generator {generator['code']}: phase imbalance"
                        f" {imbalance / 100:.2f}% over 20%"
                    ),
                }
            )
        elif imbalance > IMBALANCE_WARNING_BP:
            warnings.append(
                {
                    "code": "generator_phase_imbalance_near",
                    "message": (
                        f"generator {generator['code']}: phase imbalance"
                        f" {imbalance / 100:.2f}% over 10%"
                    ),
                }
            )
        tank = int(generator["tank_litres_x10"])
        level = int(generator["fuel_litres_x10"])
        if tank and level == 0:
            blockers.append(
                {
                    "code": "generator_fuel_empty",
                    "message": f"generator {generator['code']}: fuel tank is empty",
                }
            )
        elif tank and _percent_bp(level, tank) < LOW_FUEL_BP:
            warnings.append(
                {
                    "code": "generator_low_fuel",
                    "message": (
                        f"generator {generator['code']}: fuel"
                        f" {level / 10:.1f} L under 25% of"
                        f" {tank / 10:.1f} L tank"
                    ),
                }
            )
        generator_reports.append(
            {
                "generator_code": generator["code"],
                "kva_x10": generator["kva_x10"],
                "reserve_percent": generator["reserve_percent"],
                "rating_va": generator_rating_va(int(generator["kva_x10"])),
                "usable_va": usable,
                "demand_va": demand_va,
                "demand_kva_x100": _half_up(demand_va / 10),
                "load_percent_bp": _percent_bp(demand_va, usable),
                "phase_amps_x100": phases,
                "imbalance_bp": imbalance,
                "fuel_litres_x10": level,
                "tank_litres_x10": tank,
            }
        )
    # Equipment state, hires and inspections.
    inspection_summaries: list[dict[str, Any]] = []
    for kind in EQUIPMENT_KINDS:
        for item in sorted(used[kind].values(), key=lambda entry: str(entry["code"])):
            if item["status"] != "active":
                blockers.append(
                    {
                        "code": f"{kind}_not_active",
                        "message": f"{_LABELS[kind]} {item['code']} is {item['status']}",
                    }
                )
            hire = conn.execute(
                f"SELECT code FROM power_hires WHERE {kind}_id = ?"
                " AND status = 'out' AND starts_on <= ? AND ends_on >= ?"
                " ORDER BY code",
                (item["id"], day.isoformat(), day.isoformat()),
            ).fetchone()
            if hire is not None:
                blockers.append(
                    {
                        "code": f"{kind}_on_hire",
                        "message": (
                            f"{_LABELS[kind]} {item['code']} is out on hire {hire['code']}"
                        ),
                    }
                )
            inspection_summaries.append(_inspection_gate(conn, kind, item, day, blockers, warnings))
    incidents = _open_incidents_for_plan(conn, plan, own)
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
        "planner": plan["planner"],
        "approved_by": plan["approved_by"],
        "performance_id": performance_id,
        "loads": own,
        "load_count": len(own),
        "total_watts": sum(int(load["total_watts"]) for load in own),
        "total_va": sum(int(load["va"]) for load in own),
        "total_kva_x100": _half_up(sum(int(load["va"]) for load in own) / 10),
        "circuits": circuit_reports,
        "boards": board_reports,
        "generators": generator_reports,
        "inspections": inspection_summaries,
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

    The plan must be approved and still pass the readiness gate
    on the performance date counting only loads for that
    performance (or every performance), and the latest check of
    every one of the five kinds for that performance must be a
    pass. A missing kind blocks exactly like a failing one:
    unchecked is not checked.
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
    gate = _readiness(
        conn,
        str(plan["code"]),
        as_of=starts.date().isoformat(),
        performance_id=performance_id,
    )
    # The gate's own draft/retired blocker duplicates plan_not_approved.
    blockers.extend(
        blocker
        for blocker in gate["blockers"]
        if blocker["code"] not in ("plan_not_assessed", "plan_retired")
    )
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
        "gate": gate,
        "blockers": blockers,
        "warnings": gate["warnings"],
        "blocker_count": len(blockers),
        "warning_count": len(gate["warnings"]),
        "ready": not blockers,
    }


def _schedule_loads(conn: sqlite3.Connection, plan_code: str | None) -> list[dict[str, Any]]:
    """Loads a schedule counts: one plan's, or every live plan's."""
    if plan_code is not None:
        return list_loads(conn, plan_code=plan_code)
    return [
        load
        for load in list_loads(conn)
        if _plan_record(conn, str(load["plan_code"]))["status"] in LIVE_PLAN_STATUSES
    ]


def load_schedule(
    conn: sqlite3.Connection,
    *,
    board_code: str | None = None,
    generator_code: str | None = None,
    plan_code: str | None = None,
) -> dict[str, Any]:
    """Load schedule for one board or one generator.

    Per-circuit amps against breaker, per-phase amps, total watts
    and VA/kVA, percent of board rating (worst phase) or of
    generator usable rating, and phase imbalance. Without
    ``plan_code`` every live (non-retired) plan's loads count.
    Exactly one of ``board_code`` / ``generator_code`` is required.
    """
    if (board_code is None) == (generator_code is None):
        raise ValidationError(
            "exactly one of board or generator is required", code="schedule_scope"
        )
    loads = _schedule_loads(conn, plan_code)
    if board_code is not None:
        board = _board_record(conn, board_code)
        scoped = [load for load in loads if int(load["board_id"]) == int(board["id"])]
        phases = _phase_amps(scoped)
        rating_x100 = int(board["rating_amps"]) * 100
        worst = max(phases.values()) if phases else 0
        return {
            "scope": "board",
            "board_code": board["code"],
            "generator_code": board["generator_code"],
            "plan_code": plan_code,
            "rating_amps": board["rating_amps"],
            "capacity_va": _half_up(math.sqrt(3) * THREE_PHASE_VOLTS * int(board["rating_amps"])),
            "circuits": _circuit_schedule(conn, scoped),
            "loads": scoped,
            "phase_amps_x100": phases,
            "imbalance_bp": phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"]),
            "total_watts": sum(int(load["total_watts"]) for load in scoped),
            "total_va": sum(int(load["va"]) for load in scoped),
            "total_kva_x100": _half_up(sum(int(load["va"]) for load in scoped) / 10),
            "load_percent_bp": _percent_bp(worst, rating_x100),
        }
    generator = _generator_record(conn, str(generator_code))
    scoped = [
        load
        for load in loads
        if load["generator_id"] is not None and int(load["generator_id"]) == int(generator["id"])
    ]
    phases = _phase_amps(scoped)
    usable = generator_usable_va(int(generator["kva_x10"]), int(generator["reserve_percent"]))
    demand = sum(int(load["va"]) for load in scoped)
    boards = []
    for board in list_boards(conn, generator_code=str(generator["code"])):
        board_loads = [load for load in scoped if int(load["board_id"]) == int(board["id"])]
        board_phases = _phase_amps(board_loads)
        boards.append(
            {
                "board_code": board["code"],
                "rating_amps": board["rating_amps"],
                "phase_amps_x100": board_phases,
                "imbalance_bp": phase_imbalance_bp(
                    board_phases["L1"], board_phases["L2"], board_phases["L3"]
                ),
                "va": sum(int(load["va"]) for load in board_loads),
            }
        )
    return {
        "scope": "generator",
        "generator_code": generator["code"],
        "plan_code": plan_code,
        "kva_x10": generator["kva_x10"],
        "reserve_percent": generator["reserve_percent"],
        "rating_va": generator_rating_va(int(generator["kva_x10"])),
        "usable_va": usable,
        "boards": boards,
        "circuits": _circuit_schedule(conn, scoped),
        "loads": scoped,
        "phase_amps_x100": phases,
        "imbalance_bp": phase_imbalance_bp(phases["L1"], phases["L2"], phases["L3"]),
        "total_watts": sum(int(load["total_watts"]) for load in scoped),
        "total_va": demand,
        "total_kva_x100": _half_up(demand / 10),
        "load_percent_bp": _percent_bp(demand, usable),
    }


def _circuit_schedule(
    conn: sqlite3.Connection, loads: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Per-circuit totals for a load set, by circuit code."""
    entries: list[dict[str, Any]] = []
    for circuit_code in sorted({str(load["circuit_code"]) for load in loads}):
        circuit = _circuit_record(conn, circuit_code)
        scoped = [load for load in loads if load["circuit_code"] == circuit_code]
        amps = sum(int(load["amps_x100"]) for load in scoped)
        drop_bp: int | None = None
        if circuit["cable_id"] is not None:
            cable = _cable_record(conn, str(circuit["cable_code"]))
            drop_bp = voltage_drop_bp(
                int(cable["length_m_x10"]),
                int(cable["cross_section_mm2_x10"]),
                amps,
                str(circuit["phase"]),
            )
        entries.append(
            {
                "circuit_code": circuit_code,
                "board_code": circuit["board_code"],
                "phase": circuit["phase"],
                "breaker_amps": circuit["breaker_amps"],
                "amps_x100": amps,
                "load_percent_bp": _percent_bp(amps, int(circuit["breaker_amps"]) * 100),
                "cable_code": circuit["cable_code"],
                "voltage_drop_bp": drop_bp,
                "va": sum(int(load["va"]) for load in scoped),
            }
        )
    return entries


def shed_plan(
    conn: sqlite3.Connection,
    code: str,
    *,
    target_kva_x10: int | None = None,
) -> dict[str, Any]:
    """What to shed, in order, to get a plan under a kVA target.

    Loads shed ``shed_first`` before ``important``, largest VA
    first within a priority; ``critical`` loads never shed. The
    default target is the summed usable rating of the generators
    the plan uses (the plan's own demand for a mains-only plan,
    so nothing needs shedding). Each step carries the cumulative
    kVA shed and what remains; ``reaches_target`` is false when
    even shedding everything sheddable leaves critical load over
    the target.
    """
    plan = _plan_record(conn, code)
    loads = list_loads(conn, plan_code=str(plan["code"]))
    demand_va = sum(int(load["va"]) for load in loads)
    if target_kva_x10 is not None:
        bounded_int(target_kva_x10, "target_kva_x10", minimum=0, maximum=10_000_000)
        target_va = target_kva_x10 * 100
    else:
        used = _equipment_used(conn, loads)
        if used["generator"]:
            target_va = sum(
                generator_usable_va(int(g["kva_x10"]), int(g["reserve_percent"]))
                for g in used["generator"].values()
            )
        else:
            target_va = demand_va
    sheddable = [load for load in loads if load["priority"] in SHED_ORDER]
    sheddable.sort(
        key=lambda load: (SHED_ORDER.index(str(load["priority"])), -int(load["va"]), load["code"])
    )
    steps: list[dict[str, Any]] = []
    shed_va = 0
    for load in sheddable:
        if demand_va - shed_va <= target_va:
            break
        shed_va += int(load["va"])
        steps.append(
            {
                "load_code": load["code"],
                "description": load["description"],
                "priority": load["priority"],
                "circuit_code": load["circuit_code"],
                "va": load["va"],
                "kva_x100": load["kva_x100"],
                "cumulative_shed_va": shed_va,
                "cumulative_shed_kva_x100": _half_up(shed_va / 10),
                "remaining_va": demand_va - shed_va,
                "remaining_kva_x100": _half_up((demand_va - shed_va) / 10),
            }
        )
    critical_va = sum(int(load["va"]) for load in loads if load["priority"] == "critical")
    return {
        "plan_code": plan["code"],
        "status": plan["status"],
        "demand_va": demand_va,
        "demand_kva_x100": _half_up(demand_va / 10),
        "target_va": target_va,
        "target_kva_x100": _half_up(target_va / 10),
        "critical_va": critical_va,
        "critical_kva_x100": _half_up(critical_va / 10),
        "steps": steps,
        "shed_count": len(steps),
        "shed_va": shed_va,
        "remaining_va": demand_va - shed_va,
        "reaches_target": demand_va - shed_va <= target_va,
        "already_under": demand_va <= target_va,
    }


def inspection_report(
    conn: sqlite3.Connection,
    *,
    as_of: str,
    within_days: int = WARNING_WINDOW_DAYS,
) -> dict[str, Any]:
    """Latest-inspection state across the live fleet.

    Retired items are excluded. An item with no inspection, a
    failing latest inspection or an expired one is overdue;
    due-soon covers passing inspections expiring inside
    ``within_days`` inclusive.
    """
    day = parse_date(as_of, "as_of")
    bounded_int(within_days, "within_days", minimum=0, maximum=730)
    overdue: list[dict[str, Any]] = []
    due_soon: list[dict[str, Any]] = []
    fleet: list[tuple[str, dict[str, Any]]] = []
    for generator in list_generators(conn):
        fleet.append(("generator", generator))
    for board in list_boards(conn):
        fleet.append(("board", board))
    for cable in list_cables(conn):
        fleet.append(("cable", cable))
    for kind, item in fleet:
        if item["status"] == "retired":
            continue
        latest = _latest_inspection(conn, kind, int(item["id"]))
        entry: dict[str, Any] = {
            "equipment_kind": kind,
            "equipment_code": item["code"],
            "status": item["status"],
            "inspection_code": latest["code"] if latest is not None else None,
            "result": latest["result"] if latest is not None else None,
            "expires_on": latest["expires_on"] if latest is not None else None,
            "days_overdue": None,
            "days_until_expiry": None,
        }
        if latest is None or latest["result"] != "pass":
            overdue.append(entry)
        elif parse_date(str(latest["expires_on"])) < day:
            entry["days_overdue"] = (day - parse_date(str(latest["expires_on"]))).days
            overdue.append(entry)
        elif (parse_date(str(latest["expires_on"])) - day).days <= within_days:
            entry["days_until_expiry"] = (parse_date(str(latest["expires_on"])) - day).days
            due_soon.append(entry)
    overdue.sort(
        key=lambda e: (e["expires_on"] is not None, e["expires_on"] or "", e["equipment_code"])
    )
    due_soon.sort(key=lambda e: (str(e["expires_on"]), str(e["equipment_code"])))
    return {
        "as_of": day.isoformat(),
        "within_days": within_days,
        "overdue": overdue,
        "due_soon": due_soon,
        "overdue_count": len(overdue),
        "due_soon_count": len(due_soon),
    }


def digest(conn: sqlite3.Connection, *, as_of: str) -> dict[str, Any]:
    """Department digest: fleet, plans, incidents, diary risks.

    Fleet value counts the live (non-retired) generators, boards
    and cables at purchase cost. Maintenance spend is completed
    work only; fuel spend is every log. Expiring inspections are
    passing latest inspections running out inside 30 days;
    overdue ones (missing, failing or expired) count separately.
    Plans not ready are live plans whose readiness gate has
    blockers on ``as_of``. Attention counts what needs a person:
    open critical incidents, overdue inspections, overdue hire
    returns, low-fuel generators, and approved plans that no
    longer pass their gate.
    """
    day = parse_date(as_of, "as_of")
    counts: dict[str, dict[str, int]] = {}
    fleet_value = 0
    maintenance_value = 0
    for kind in EQUIPMENT_KINDS:
        kind_counts = {status: 0 for status in EQUIPMENT_STATUSES}
        for row in conn.execute(
            f"SELECT status, purchase_cost_cents FROM {_TABLES[kind]}"
        ).fetchall():
            kind_counts[str(row["status"])] += 1
            if row["status"] != "retired":
                fleet_value += int(row["purchase_cost_cents"])
            if row["status"] == "maintenance":
                maintenance_value += int(row["purchase_cost_cents"])
        counts[kind] = kind_counts
    plan_counts = {status: 0 for status in PLAN_STATUSES}
    for row in conn.execute("SELECT status FROM power_plans").fetchall():
        plan_counts[str(row["status"])] += 1
    spend_row = conn.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS total FROM power_maintenance"
        " WHERE status = 'done'"
    ).fetchone()
    by_kind = {kind: 0 for kind in MAINTENANCE_KINDS}
    for row in conn.execute(
        "SELECT kind, COALESCE(SUM(cost_cents), 0) AS total"
        " FROM power_maintenance WHERE status = 'done' GROUP BY kind"
    ).fetchall():
        by_kind[str(row["kind"])] = int(row["total"])
    fuel = fuel_report(conn)
    open_by_severity = {severity: 0 for severity in INCIDENT_SEVERITIES}
    for row in conn.execute(
        "SELECT severity, COUNT(*) AS n FROM power_incidents"
        " WHERE status IN ('open', 'under_review') GROUP BY severity"
    ).fetchall():
        open_by_severity[str(row["severity"])] = int(row["n"])
    inspections = inspection_report(conn, as_of=day.isoformat())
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
        + inspections["overdue_count"]
        + len(overdue_hires)
        + fuel["low_fuel_count"]
        + len(approved_blocked)
    )
    return {
        "as_of": day.isoformat(),
        "generator_counts": counts["generator"],
        "board_counts": counts["board"],
        "cable_counts": counts["cable"],
        "fleet_count": sum(
            sum(kind_counts.values()) - kind_counts["retired"] for kind_counts in counts.values()
        ),
        "fleet_value_cents": fleet_value,
        "value_in_maintenance_cents": maintenance_value,
        "plan_counts": plan_counts,
        "maintenance_spend_cents": int(spend_row["total"]) if spend_row is not None else 0,
        "maintenance_by_kind_cents": by_kind,
        "fuel_spend_cents": fuel["total_cost_cents"],
        "fuel_litres_x10": fuel["total_litres_x10"],
        "low_fuel_generators": fuel["low_fuel_generators"],
        "low_fuel_count": fuel["low_fuel_count"],
        "open_incidents_by_severity": open_by_severity,
        "open_incident_count": sum(open_by_severity.values()),
        "overdue_inspections": inspections["overdue"],
        "overdue_inspection_count": inspections["overdue_count"],
        "expiring_inspections": inspections["due_soon"],
        "expiring_inspection_count": inspections["due_soon_count"],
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
