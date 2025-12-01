"""Water effects: model arithmetic, safety gates, cascades, digest."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, people, portability, productions, venues, waterfx
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

WATER_TABLES = (
    "water_tanks",
    "water_pumps",
    "water_operators",
    "water_plans",
    "water_rigs",
    "water_cues",
    "water_quality_tests",
    "water_dosing",
    "water_checks",
    "water_usage",
    "water_incidents",
    "water_maintenance",
    "water_hires",
)


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venue, productions, people and performances; returns perf ids.

    Ada is the certified operator (to 2027), Ben a certified
    operator whose ticket runs out 2022-03-20, Mia the responsible
    person, Ivy inactive. Hamlet plays 2022-03-02 and 2022-03-03
    evenings; Othello is a different production for mismatches.
    """
    venues.add_venue(conn, ACTOR, code="grand", name="Grand Theatre")
    venues.add_stage(conn, ACTOR, venue_code="GRAND", code="main", name="Main Stage")
    venues.add_venue(conn, ACTOR, code="annex", name="Annex")
    venues.add_stage(conn, ACTOR, venue_code="ANNEX", code="main", name="Annex Stage")
    productions.add_production(conn, ACTOR, code="hamlet", title="Hamlet", runtime_minutes=120)
    productions.add_production(conn, ACTOR, code="othello", title="Othello")
    productions.set_production_status(conn, ACTOR, "HAMLET", "approved")
    productions.set_production_status(conn, ACTOR, "OTHELLO", "approved")
    for code, name in (
        ("ada", "Ada Operator"),
        ("ben", "Ben Operator"),
        ("mia", "Mia Manager"),
        ("sam", "Sam Stage"),
        ("ivy", "Ivy Inactive"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
    people.set_person_status(conn, ACTOR, "IVY", "inactive")
    waterfx.add_operator(
        conn,
        ACTOR,
        code="op-ada",
        person_code="ADA",
        role="operator",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    waterfx.add_operator(
        conn,
        ACTOR,
        code="op-ben",
        person_code="BEN",
        role="operator",
        certified_on="2025-03-21",
        expires_on="2026-03-20",
    )
    waterfx.add_operator(
        conn,
        ACTOR,
        code="rp-mia",
        person_code="MIA",
        role="responsible_person",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    performances = {}
    for label, production, venue, starts in (
        ("evening", "HAMLET", "GRAND", "2026-03-02T19:30"),
        ("next", "HAMLET", "GRAND", "2026-03-03T19:30"),
        ("other", "OTHELLO", "ANNEX", "2026-03-02T20:00"),
    ):
        made = boxoffice.add_performance(
            conn,
            ACTOR,
            production_code=production,
            venue_code=venue,
            stage_code="MAIN",
            starts_at=starts,
        )
        performances[label] = int(made["id"])
    return performances


def fleet(conn: sqlite3.Connection) -> None:
    """A full 2000 L tank, a 120 L/min pump and a passing test.

    The quality test (50 cfu/L at 18.5 C on 2022-02-25) expires
    2022-03-27, thirty days later.
    """
    waterfx.add_tank(
        conn,
        ACTOR,
        code="tank1",
        name="Main Reservoir",
        capacity_litres=2000,
        level_litres=2000,
        purchase_cost_cents=300_000,
    )
    waterfx.add_pump(
        conn,
        ACTOR,
        code="pump1",
        name="Main Pump",
        tank_code="TANK1",
        flow_l_min=120,
        pressure_bar_x10=35,
        purchase_cost_cents=180_000,
    )
    waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q1",
        tank_code="TANK1",
        tested_on="2026-02-25",
        tested_by="Ada Operator",
        cfu_per_litre=50,
        temperature_c_x10=185,
        lab="City Water Lab",
    )


def plan(conn: sqlite3.Connection, code: str = "plan1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "Rain Ghost",
        "stage_area_m2_x10": 800,
        "floor_limit_kg_m2_x10": 150,
        "drainage_l_min": 20,
        "refill_cost_cents_per_litre": 2,
        "operator_code": "ADA",
    }
    values.update(overrides)
    return waterfx.add_plan(conn, ACTOR, **values)  # type: ignore[arg-type]


def rigs(conn: sqlite3.Connection, plan_code: str = "PLAN1", prefix: str = "") -> None:
    """Rain rig (max 80) and curtain rig (max 60) on pump1/tank1."""
    waterfx.add_rig(
        conn,
        ACTOR,
        code=f"{prefix}rain1",
        plan_code=plan_code,
        name="Rain Bar",
        kind="rain",
        pump_code="PUMP1",
        tank_code="TANK1",
        max_flow_l_min=80,
        purchase_cost_cents=90_000,
    )
    waterfx.add_rig(
        conn,
        ACTOR,
        code=f"{prefix}curt1",
        plan_code=plan_code,
        name="Water Curtain",
        kind="water_curtain",
        pump_code="PUMP1",
        tank_code="TANK1",
        max_flow_l_min=60,
        purchase_cost_cents=70_000,
    )


def cues(conn: sqlite3.Connection, plan_code: str = "PLAN1", prefix: str = "") -> None:
    """Three cues totalling 270 litres; peak standing 160 litres.

    Cue 1: rain 60 L/min for 120 s from 0 (120 L). Cue 2: curtain
    40 L/min for 180 s from 60 (120 L, overlapping cue 1 at a
    simultaneous 100 L/min). Cue 3: rain 30 L/min for 60 s from
    300 (30 L). Against 20 L/min drainage the standing water runs
    40, 120, 160 (peak at 240 s), 140, then 150 litres.
    """
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code=plan_code,
        rig_code=f"{prefix}RAIN1",
        sequence=1,
        description="Rain reveal",
        flow_l_min=60,
        duration_seconds=120,
        start_offset_seconds=0,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code=plan_code,
        rig_code=f"{prefix}CURT1",
        sequence=2,
        description="Curtain duet",
        flow_l_min=40,
        duration_seconds=180,
        start_offset_seconds=60,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code=plan_code,
        rig_code=f"{prefix}RAIN1",
        sequence=3,
        description="Final drizzle",
        flow_l_min=30,
        duration_seconds=60,
        start_offset_seconds=300,
    )


def rigged_plan(conn: sqlite3.Connection, code: str = "PLAN1") -> dict:
    """Plan with rigs and cues, risk assessed on 2022-03-01."""
    made = plan(conn, code.lower())
    rigs(conn, code)
    cues(conn, code)
    waterfx.assess_plan(conn, ACTOR, code, as_of="2026-03-01")
    return made


def approved_plan(conn: sqlite3.Connection, code: str = "PLAN1") -> dict:
    rigged_plan(conn, code)
    return waterfx.approve_plan(conn, ACTOR, code, as_of="2026-03-01", approver="Mia Manager")


def blocker_codes(report: dict) -> list[str]:
    return [blocker["code"] for blocker in report["blockers"]]


def warning_codes(report: dict) -> list[str]:
    return [warning["code"] for warning in report["warnings"]]


# -------------------------------------------------------------------- model


def test_model_arithmetic_exact() -> None:
    # Cue volume: flow * duration / 60 litres, in millilitres.
    assert waterfx.cue_volume_ml(60, 120) == 120_000
    assert waterfx.cue_volume_ml(40, 180) == 120_000
    assert waterfx.cue_volume_ml(30, 60) == 30_000
    # 7 L/min for 30 s is 3.5 litres exactly.
    assert waterfx.cue_volume_ml(7, 30) == 3_500
    # 1 L/min for 1 s is 16.666 ml, rounded half up to 17.
    assert waterfx.cue_volume_ml(1, 1) == 17
    assert waterfx.cue_volume_ml(0, 600) == 0
    # Reserve is 5% of capacity; usable and available exclude it.
    assert waterfx.RESERVE_BP == 500
    assert waterfx.reserve_litres(2000) == 100
    assert waterfx.usable_capacity_litres(2000) == 1900
    assert waterfx.available_litres(2000, 2000) == 1900
    assert waterfx.available_litres(500, 2000) == 400
    assert waterfx.available_litres(50, 2000) == 0  # below the reserve
    # Floor load and depth: 160 litres over 80.0 m2 is 2.00 of each.
    assert waterfx.floor_load_kg_m2_x100(160_000, 800) == 200
    assert waterfx.depth_mm_x100(160_000, 800) == 200
    # 1000 litres over 100.0 m2: 10.00 kg/m2, 10.00 mm deep.
    assert waterfx.floor_load_kg_m2_x100(1_000_000, 1000) == 1000
    assert waterfx.depth_mm_x100(1_000_000, 1000) == 1000
    # Dosing: 4 ml into 2000 litres is 2.00 ppm (chlorine band).
    assert waterfx.concentration_ppm_x100(4, 2000) == 200
    assert waterfx.concentration_ppm_x100(1, 2000) == 50
    assert waterfx.concentration_ppm_x100(100, 2000) == 5000
    assert waterfx.CHEMICAL_BANDS_PPM_X100["chlorine"] == (100, 300)
    assert waterfx.CHEMICAL_BANDS_PPM_X100["ph_adjuster"] is None
    # Temperature band: below 20.0 cold, above 60.0 hot, else danger.
    assert waterfx.temperature_state(199) == "cold"
    assert waterfx.temperature_state(200) == "danger"
    assert waterfx.temperature_state(600) == "danger"
    assert waterfx.temperature_state(601) == "hot"
    # cfu: under 100 ok, under 1000 warning, at/over failing.
    assert waterfx.cfu_state(99) == "ok"
    assert waterfx.cfu_state(100) == "warning"
    assert waterfx.cfu_state(999) == "warning"
    assert waterfx.cfu_state(1000) == "failing"
    with pytest.raises(ValidationError):
        waterfx.cue_volume_ml(-1, 60)
    with pytest.raises(ValidationError):
        waterfx.floor_load_kg_m2_x100(1000, 0)
    with pytest.raises(ValidationError):
        waterfx.concentration_ppm_x100(10, 0)


def test_simulation_timeline_exact() -> None:
    timeline = [
        {"flow_l_min": 60, "duration_seconds": 120, "start_offset_seconds": 0},
        {"flow_l_min": 40, "duration_seconds": 180, "start_offset_seconds": 60},
        {"flow_l_min": 30, "duration_seconds": 60, "start_offset_seconds": 300},
    ]
    result = waterfx.simulate_timeline(timeline, 20)
    # Segments: 0-60 net +40, 60-120 net +80, 120-240 net +40,
    # 240-300 drainage only -20, 300-360 net +10 (all litres).
    assert [s["standing_ml_after"] for s in result["segments"]] == [
        40_000,
        120_000,
        160_000,
        140_000,
        150_000,
    ]
    assert [s["inflow_l_min"] for s in result["segments"]] == [60, 100, 40, 0, 30]
    assert result["peak_standing_ml"] == 160_000
    assert result["peak_at_seconds"] == 240
    assert result["final_standing_ml"] == 150_000
    assert result["total_inflow_ml"] == 270_000
    assert result["drained_ml"] == 120_000
    # Drainage stronger than inflow never drives standing negative.
    drained = waterfx.simulate_timeline(
        [{"flow_l_min": 10, "duration_seconds": 60, "start_offset_seconds": 0}], 50
    )
    assert drained["peak_standing_ml"] == 0
    assert drained["final_standing_ml"] == 0
    assert drained["total_inflow_ml"] == 10_000
    assert waterfx.simulate_timeline([], 20)["peak_standing_ml"] == 0


# -------------------------------------------------------------------- tanks


def test_tank_registration_fill_drain_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    tank = waterfx.get_tank(conn, "TANK1")
    assert tank["status"] == "active"
    assert tank["reserve_litres"] == 100
    assert tank["usable_capacity_litres"] == 1900
    assert tank["available_litres"] == 1900
    assert tank["level_bp"] == 10_000
    assert tank["latest_quality_test_code"] == "Q1"
    assert tank["latest_quality_expires_on"] == "2026-03-27"
    assert tank["latest_cfu_per_litre"] == 50
    with pytest.raises(ConflictError) as exc:
        waterfx.add_tank(conn, ACTOR, code="tank1", name="Again", capacity_litres=100)
    assert exc.value.code == "water_tank_exists"
    with pytest.raises(ValidationError) as exc:
        waterfx.add_tank(
            conn, ACTOR, code="t2", name="Overfull", capacity_litres=100, level_litres=101
        )
    assert exc.value.code == "water_tank_overfill"
    with pytest.raises(ValidationError):
        waterfx.add_tank(conn, ACTOR, code="t2", name="Zero", capacity_litres=0)
    with pytest.raises(ValidationError):
        waterfx.add_tank(
            conn,
            ACTOR,
            code="t2",
            name="Costly",
            capacity_litres=100,
            purchase_cost_cents=-1,
        )
    drained = waterfx.drain_tank(conn, ACTOR, "TANK1", litres=500)
    assert drained["level_litres"] == 1500
    assert drained["available_litres"] == 1400
    with pytest.raises(StateError) as exc:
        waterfx.fill_tank(conn, ACTOR, "TANK1", litres=501)
    assert exc.value.code == "water_tank_overfill"
    filled = waterfx.fill_tank(conn, ACTOR, "TANK1", litres=500)
    assert filled["level_litres"] == 2000
    with pytest.raises(StateError) as exc:
        waterfx.drain_tank(conn, ACTOR, "TANK1", litres=2001)
    assert exc.value.code == "water_tank_underflow"
    with pytest.raises(ValidationError):
        waterfx.fill_tank(conn, ACTOR, "TANK1", litres=0)
    with pytest.raises(NotFoundError) as exc:
        waterfx.get_tank(conn, "NOPE")
    assert exc.value.code == "water_tank_not_found"
    assert [t["code"] for t in waterfx.list_tanks(conn, status="active")] == ["TANK1"]
    retired = waterfx.retire_tank(conn, ACTOR, "TANK1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        waterfx.retire_tank(conn, ACTOR, "TANK1")
    assert exc.value.code == "no_change"
    with pytest.raises(StateError) as exc:
        waterfx.fill_tank(conn, ACTOR, "TANK1", litres=1)
    assert exc.value.code == "water_tank_not_active"


def test_pump_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    pump = waterfx.get_pump(conn, "PUMP1")
    assert pump["tank_code"] == "TANK1"
    assert pump["flow_l_min"] == 120
    assert pump["pressure_bar_x10"] == 35
    assert pump["rig_count"] == 0
    with pytest.raises(ConflictError) as exc:
        waterfx.add_pump(
            conn,
            ACTOR,
            code="pump1",
            name="Again",
            tank_code="TANK1",
            flow_l_min=10,
            pressure_bar_x10=10,
        )
    assert exc.value.code == "water_pump_exists"
    with pytest.raises(ValidationError):
        waterfx.add_pump(
            conn,
            ACTOR,
            code="p2",
            name="No flow",
            tank_code="TANK1",
            flow_l_min=0,
            pressure_bar_x10=10,
        )
    with pytest.raises(ValidationError):
        waterfx.add_pump(
            conn,
            ACTOR,
            code="p2",
            name="No pressure",
            tank_code="TANK1",
            flow_l_min=10,
            pressure_bar_x10=0,
        )
    with pytest.raises(NotFoundError) as exc:
        waterfx.add_pump(
            conn,
            ACTOR,
            code="p2",
            name="Orphan",
            tank_code="NOPE",
            flow_l_min=10,
            pressure_bar_x10=10,
        )
    assert exc.value.code == "water_tank_not_found"
    assert [p["code"] for p in waterfx.list_pumps(conn, tank_code="TANK1")] == ["PUMP1"]
    waterfx.retire_tank(conn, ACTOR, "TANK1")
    with pytest.raises(StateError) as exc:
        waterfx.add_pump(
            conn,
            ACTOR,
            code="p2",
            name="Late",
            tank_code="TANK1",
            flow_l_min=10,
            pressure_bar_x10=10,
        )
    assert exc.value.code == "water_tank_retired"
    assert waterfx.retire_pump(conn, ACTOR, "PUMP1")["status"] == "retired"


def test_asset_retire_refused_while_out_or_in_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    waterfx.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="rig",
        asset_code="CURT1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    waterfx.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        waterfx.retire_rig(conn, ACTOR, "CURT1")
    assert exc.value.code == "water_rig_on_hire"
    waterfx.hire_return(conn, ACTOR, "H1", condition_in="good")
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="pump",
        asset_code="PUMP1",
        kind="repair",
        scheduled_on="2026-04-01",
    )
    waterfx.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        waterfx.retire_pump(conn, ACTOR, "PUMP1")
    assert exc.value.code == "water_pump_in_maintenance"


# ---------------------------------------------------------------- operators


def test_operator_certification_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    ada = waterfx.get_operator(conn, "OP-ADA")
    assert ada["person_code"] == "ADA"
    assert ada["role"] == "operator"
    assert [o["code"] for o in waterfx.list_operators(conn, role="operator")] == [
        "OP-ADA",
        "OP-BEN",
    ]
    assert len(waterfx.list_operators(conn, person_code="MIA")) == 1
    with pytest.raises(ConflictError) as exc:
        waterfx.add_operator(
            conn,
            ACTOR,
            code="op-ada2",
            person_code="ADA",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "water_operator_exists"
    with pytest.raises(ValidationError) as exc:
        waterfx.add_operator(
            conn,
            ACTOR,
            code="rp-sam",
            person_code="SAM",
            role="responsible_person",
            certified_on="2026-01-01",
            expires_on="2026-01-01",
        )
    assert exc.value.code == "certification_window"
    with pytest.raises(StateError) as exc:
        waterfx.add_operator(
            conn,
            ACTOR,
            code="op-ivy",
            person_code="IVY",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "person_inactive"
    suspended = waterfx.suspend_operator(conn, ACTOR, "OP-BEN")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError) as exc:
        waterfx.suspend_operator(conn, ACTOR, "OP-BEN")
    assert exc.value.code == "no_change"
    assert (
        waterfx.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-01")["status"] == "active"
    )
    with pytest.raises(StateError) as exc:
        waterfx.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # Past expiry, reactivation marks the record expired instead.
    with pytest.raises(StateError) as exc:
        waterfx.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-21")
    assert exc.value.code == "water_operator_expired"
    assert waterfx.get_operator(conn, "OP-BEN")["status"] == "expired"
    with pytest.raises(StateError) as exc:
        waterfx.suspend_operator(conn, ACTOR, "OP-BEN")
    assert exc.value.code == "water_operator_expired"


# -------------------------------------------------------------------- plans


def test_plan_assessment_prerequisites(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    made = plan(conn, operator_code=None)
    assert made["status"] == "draft"
    assert made["operator_code"] is None
    with pytest.raises(StateError) as exc:
        waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert exc.value.code == "water_plan_not_assessable"
    assert "no certified operator" in exc.value.message
    assert "no rigs" in exc.value.message
    assert "no cues" in exc.value.message
    # Mia is certified as responsible person, not operator: no good.
    with pytest.raises(StateError) as exc:
        waterfx.set_plan_operator(conn, ACTOR, "PLAN1", "MIA")
    assert exc.value.code == "operator_uncertified"
    waterfx.set_plan_operator(conn, ACTOR, "PLAN1", "ADA", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        waterfx.set_plan_operator(conn, ACTOR, "PLAN1", "ADA")
    assert exc.value.code == "no_change"
    rigs(conn)
    with pytest.raises(StateError) as exc:
        waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert "no cues" in exc.value.message
    cues(conn)
    assessed = waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert assessed["status"] == "risk_assessed"
    assert assessed["rig_count"] == 2
    assert assessed["cue_count"] == 3
    assert assessed["total_volume_ml"] == 270_000
    assert assessed["peak_standing_ml"] == 160_000
    assert assessed["peak_at_seconds"] == 240
    assert assessed["floor_load_kg_m2_x100"] == 200
    assert assessed["depth_mm_x100"] == 200
    with pytest.raises(StateError) as exc:
        waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # Ben's ticket ends 2022-03-20: current on the day, not after.
    plan(conn, "plan2", operator_code="BEN")
    rigs(conn, "PLAN2", prefix="b-")
    cues(conn, "PLAN2", prefix="b-")
    with pytest.raises(StateError) as exc:
        waterfx.assess_plan(conn, ACTOR, "PLAN2", as_of="2026-03-21")
    assert "certification is expired" in exc.value.message
    waterfx.suspend_operator(conn, ACTOR, "OP-ADA")
    plan(conn, "plan3", operator_code="ADA")
    rigs(conn, "PLAN3", prefix="c-")
    cues(conn, "PLAN3", prefix="c-")
    with pytest.raises(StateError) as exc:
        waterfx.assess_plan(conn, ACTOR, "PLAN3", as_of="2026-03-01")
    assert "certification is suspended" in exc.value.message


def test_plan_on_frozen_production_refused(conn: sqlite3.Connection) -> None:
    house(conn)
    productions.add_production(conn, ACTOR, code="closed1", title="Closed Show")
    productions.set_production_status(conn, ACTOR, "CLOSED1", "cancelled")
    with pytest.raises(StateError) as exc:
        plan(conn, production_code="CLOSED1")
    assert exc.value.code == "production_frozen"
    with pytest.raises(ValidationError):
        plan(conn, stage_area_m2_x10=0)
    with pytest.raises(ValidationError):
        plan(conn, drainage_l_min=-1)


def test_approval_gate_and_separation_of_duties(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["blockers"] == []
    assert report["total_volume_ml"] == 270_000
    assert report["peak_standing_ml"] == 160_000
    assert report["floor_load_kg_m2_x100"] == 200
    assert report["tanks"][0]["demand_ml"] == 270_000
    assert report["tanks"][0]["available_litres"] == 1900
    assert report["pumps"][0]["peak_simultaneous_flow_l_min"] == 100
    # The operator cannot approve their own plan.
    with pytest.raises(StateError) as exc:
        waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Ada Operator")
    assert exc.value.code == "approver_is_operator"
    approved = waterfx.approve_plan(
        conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager"
    )
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "Mia Manager"
    with pytest.raises(StateError) as exc:
        waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # Approved plans are frozen against rigs, cues and operator swaps.
    with pytest.raises(StateError) as exc:
        waterfx.add_rig(
            conn,
            ACTOR,
            code="mist1",
            plan_code="PLAN1",
            name="Mist",
            kind="mist",
            pump_code="PUMP1",
            tank_code="TANK1",
            max_flow_l_min=10,
        )
    assert exc.value.code == "water_plan_approved"
    with pytest.raises(StateError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="RAIN1",
            sequence=4,
            description="Late",
            flow_l_min=10,
            duration_seconds=60,
            start_offset_seconds=400,
        )
    assert exc.value.code == "water_plan_approved"
    with pytest.raises(StateError) as exc:
        waterfx.set_plan_operator(conn, ACTOR, "PLAN1", "BEN")
    assert exc.value.code == "water_plan_approved"


def test_approval_refused_from_draft_and_with_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    cues(conn)
    with pytest.raises(StateError) as exc:
        waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert exc.value.code == "water_plan_not_assessed"
    waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    # Drain the tank below the cue demand: approval must refuse.
    waterfx.drain_tank(conn, ACTOR, "TANK1", litres=1800)
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "insufficient_tank_volume" in blocker_codes(report)
    with pytest.raises(StateError) as exc:
        waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "water_plan_not_ready"
    retired = waterfx.retire_plan(conn, ACTOR, "PLAN1")
    assert retired["status"] == "retired"
    assert "plan_retired" in blocker_codes(waterfx.readiness(conn, "PLAN1", as_of="2026-03-01"))
    with pytest.raises(StateError) as exc:
        waterfx.retire_plan(conn, ACTOR, "PLAN1")
    assert exc.value.code == "no_change"


# --------------------------------------------------------------------- rigs


def test_rig_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    waterfx.add_tank(conn, ACTOR, code="tank2", name="Spare", capacity_litres=500, level_litres=500)
    waterfx.add_pump(
        conn,
        ACTOR,
        code="pump2",
        name="Spare Pump",
        tank_code="TANK2",
        flow_l_min=40,
        pressure_bar_x10=20,
    )
    plan(conn)
    rigs(conn)
    rain = waterfx.get_rig(conn, "RAIN1")
    assert rain["kind"] == "rain"
    assert rain["pump_code"] == "PUMP1"
    assert rain["tank_code"] == "TANK1"
    assert rain["max_flow_l_min"] == 80
    with pytest.raises(ConflictError) as exc:
        waterfx.add_rig(
            conn,
            ACTOR,
            code="rain1",
            plan_code="PLAN1",
            name="Again",
            kind="rain",
            pump_code="PUMP1",
            tank_code="TANK1",
            max_flow_l_min=10,
        )
    assert exc.value.code == "water_rig_exists"
    # Pump plumbed to another tank.
    with pytest.raises(ValidationError) as exc:
        waterfx.add_rig(
            conn,
            ACTOR,
            code="fall1",
            plan_code="PLAN1",
            name="Waterfall",
            kind="waterfall",
            pump_code="PUMP2",
            tank_code="TANK1",
            max_flow_l_min=10,
        )
    assert exc.value.code == "pump_tank_mismatch"
    # Rig maximum over the pump's flow.
    with pytest.raises(ValidationError) as exc:
        waterfx.add_rig(
            conn,
            ACTOR,
            code="fall1",
            plan_code="PLAN1",
            name="Waterfall",
            kind="waterfall",
            pump_code="PUMP1",
            tank_code="TANK1",
            max_flow_l_min=121,
        )
    assert exc.value.code == "rig_flow_over_pump"
    with pytest.raises(ValidationError):
        waterfx.add_rig(
            conn,
            ACTOR,
            code="fall1",
            plan_code="PLAN1",
            name="Waterfall",
            kind="geyser",
            pump_code="PUMP1",
            tank_code="TANK1",
            max_flow_l_min=10,
        )
    assert [r["code"] for r in waterfx.list_rigs(conn, kind="rain")] == ["RAIN1"]
    assert len(waterfx.list_rigs(conn, plan_code="PLAN1")) == 2
    # A pump in maintenance takes no new rigs.
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="svc1",
        asset_kind="pump",
        asset_code="PUMP2",
        kind="pump_service",
        scheduled_on="2026-03-01",
    )
    waterfx.start_maintenance(conn, ACTOR, "SVC1")
    assert waterfx.get_pump(conn, "PUMP2")["status"] == "maintenance"
    with pytest.raises(StateError) as exc:
        waterfx.add_rig(
            conn,
            ACTOR,
            code="mist1",
            plan_code="PLAN1",
            name="Mist",
            kind="mist",
            pump_code="PUMP2",
            tank_code="TANK2",
            max_flow_l_min=10,
        )
    assert exc.value.code == "water_pump_not_active"


# --------------------------------------------------------------------- cues


def test_cue_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    plan(conn, "plan2")
    rigs(conn, "PLAN2", prefix="b-")
    cue = waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="RAIN1",
        sequence=1,
        description="Rain reveal",
        flow_l_min=60,
        duration_seconds=120,
        start_offset_seconds=0,
    )
    assert cue["volume_ml"] == 120_000
    assert cue["volume_litres"] == 120.0
    assert cue["end_offset_seconds"] == 120
    with pytest.raises(ConflictError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="CURT1",
            sequence=1,
            description="Clash",
            flow_l_min=10,
            duration_seconds=60,
            start_offset_seconds=200,
        )
    assert exc.value.code == "water_cue_exists"
    # Flow over the rig maximum.
    with pytest.raises(ValidationError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="RAIN1",
            sequence=2,
            description="Too much",
            flow_l_min=81,
            duration_seconds=60,
            start_offset_seconds=200,
        )
    assert exc.value.code == "cue_flow_over_rig_max"
    # Rig from another plan.
    with pytest.raises(ValidationError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="B-RAIN1",
            sequence=2,
            description="Wrong plan",
            flow_l_min=10,
            duration_seconds=60,
            start_offset_seconds=200,
        )
    assert exc.value.code == "rig_plan_mismatch"
    # Same rig overlapping itself.
    with pytest.raises(ConflictError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="RAIN1",
            sequence=2,
            description="Overlap",
            flow_l_min=10,
            duration_seconds=60,
            start_offset_seconds=60,
        )
    assert exc.value.code == "cue_rig_overlap"
    # Start offsets may not go backwards as the sequence advances.
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="CURT1",
        sequence=2,
        description="Curtain",
        flow_l_min=40,
        duration_seconds=180,
        start_offset_seconds=60,
    )
    with pytest.raises(ValidationError) as exc:
        waterfx.add_cue(
            conn,
            ACTOR,
            plan_code="PLAN1",
            rig_code="CURT1",
            sequence=3,
            description="Backwards",
            flow_l_min=10,
            duration_seconds=10,
            start_offset_seconds=30,
        )
    assert exc.value.code == "cue_timeline_order"
    assert [c["sequence"] for c in waterfx.list_cues(conn, plan_code="PLAN1")] == [1, 2]
    assert len(waterfx.list_cues(conn, rig_code="RAIN1")) == 1


def test_cue_sequence_gap_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="RAIN1",
        sequence=2,
        description="Second first",
        flow_l_min=60,
        duration_seconds=120,
        start_offset_seconds=0,
    )
    waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "cue_sequence_gap" in blocker_codes(report)
    with pytest.raises(StateError) as exc:
        waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "water_plan_not_ready"


def test_readiness_physics_gates(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Floor limit 1.0 kg/m2: the 2.00 kg/m2 peak load blocks.
    plan(conn, floor_limit_kg_m2_x10=10)
    rigs(conn)
    cues(conn)
    waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "floor_load_over_limit" in blocker_codes(report)
    assert report["floor_load_kg_m2_x100"] == 200
    # Simultaneous demand over the pump: rain 80 + curtain 60 = 140
    # against a 120 L/min pump, overlapping from 0.
    plan(conn, "plan2")
    rigs(conn, "PLAN2", prefix="b-")
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN2",
        rig_code="B-RAIN1",
        sequence=1,
        description="Full rain",
        flow_l_min=80,
        duration_seconds=60,
        start_offset_seconds=0,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN2",
        rig_code="B-CURT1",
        sequence=2,
        description="Full curtain",
        flow_l_min=60,
        duration_seconds=60,
        start_offset_seconds=0,
    )
    waterfx.assess_plan(conn, ACTOR, "PLAN2", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN2", as_of="2026-03-01")
    assert "pump_flow_insufficient" in blocker_codes(report)
    assert report["pumps"][0]["peak_simultaneous_flow_l_min"] == 140
    # Cumulative volume over usable capacity: 40 minutes at
    # 60 L/min is 2400 litres against 1900 usable.
    plan(conn, "plan3")
    rigs(conn, "PLAN3", prefix="c-")
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN3",
        rig_code="C-RAIN1",
        sequence=1,
        description="Endless rain",
        flow_l_min=60,
        duration_seconds=2400,
        start_offset_seconds=0,
    )
    waterfx.assess_plan(conn, ACTOR, "PLAN3", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN3", as_of="2026-03-01")
    assert "cumulative_over_usable_capacity" in blocker_codes(report)
    assert "insufficient_tank_volume" in blocker_codes(report)
    assert report["tanks"][0]["demand_ml"] == 2_400_000


# ------------------------------------------------------------ quality tests


def test_quality_thresholds_and_latest_governs(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    # Warning band cfu and near-band temperature warn, not block.
    made = waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q2",
        tank_code="TANK1",
        tested_on="2026-02-26",
        tested_by="Ada Operator",
        cfu_per_litre=150,
        temperature_c_x10=190,
    )
    assert made["passed"] is True
    assert made["cfu_state"] == "warning"
    assert made["temperature_state"] == "cold"
    assert made["expires_on"] == "2026-03-28"
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    assert "quality_cfu_warning" in warning_codes(report)
    assert "temperature_near_danger_band" in warning_codes(report)
    # Danger-band temperature blocks even with clean cfu.
    made = waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q3",
        tank_code="TANK1",
        tested_on="2026-02-27",
        tested_by="Ada Operator",
        cfu_per_litre=10,
        temperature_c_x10=220,
    )
    assert made["passed"] is False
    assert made["temperature_state"] == "danger"
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "temperature_danger_band" in blocker_codes(report)
    # A newer passing test governs again; hot storage also passes.
    made = waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q4",
        tank_code="TANK1",
        tested_on="2026-02-28",
        tested_by="Ada Operator",
        cfu_per_litre=10,
        temperature_c_x10=650,
        valid_days=10,
    )
    assert made["passed"] is True
    assert made["temperature_state"] == "hot"
    assert made["expires_on"] == "2026-03-10"
    assert waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    # Expired latest test blocks; expiring soon warns first.
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-05")
    assert "quality_test_expiring" in warning_codes(report)
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-11")
    assert "quality_test_expired" in blocker_codes(report)
    assert [q["code"] for q in waterfx.list_quality_tests(conn, tank_code="TANK1")] == [
        "Q1",
        "Q2",
        "Q3",
        "Q4",
    ]
    with pytest.raises(ConflictError) as exc:
        waterfx.add_quality_test(
            conn,
            ACTOR,
            code="q1",
            tank_code="TANK1",
            tested_on="2026-03-01",
            tested_by="Ada Operator",
            cfu_per_litre=0,
            temperature_c_x10=100,
        )
    assert exc.value.code == "water_quality_test_exists"


def test_failing_quality_test_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    made = waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q-bad",
        tank_code="TANK1",
        tested_on="2026-03-02",
        tested_by="Ada Operator",
        cfu_per_litre=1000,
        temperature_c_x10=185,
    )
    assert made["passed"] is False
    assert made["cfu_state"] == "failing"
    assert made["dropped_plans"] == ["PLAN1"]
    assert waterfx.get_plan(conn, "PLAN1")["status"] == "risk_assessed"
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-02")
    assert "quality_cfu_over_limit" in blocker_codes(report)
    # A tank with no test at all blocks readiness too.
    waterfx.add_tank(
        conn,
        ACTOR,
        code="tank2",
        name="Untested",
        capacity_litres=500,
        level_litres=500,
    )
    waterfx.add_pump(
        conn,
        ACTOR,
        code="pump2",
        name="Spare Pump",
        tank_code="TANK2",
        flow_l_min=40,
        pressure_bar_x10=20,
    )
    plan(conn, "plan2")
    waterfx.add_rig(
        conn,
        ACTOR,
        code="mist1",
        plan_code="PLAN2",
        name="Mist",
        kind="mist",
        pump_code="PUMP2",
        tank_code="TANK2",
        max_flow_l_min=10,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN2",
        rig_code="MIST1",
        sequence=1,
        description="Mist",
        flow_l_min=5,
        duration_seconds=60,
        start_offset_seconds=0,
    )
    waterfx.assess_plan(conn, ACTOR, "PLAN2", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN2", as_of="2026-03-01")
    assert "quality_test_missing" in blocker_codes(report)


def test_quality_report(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    waterfx.add_tank(
        conn,
        ACTOR,
        code="tank2",
        name="Untested",
        capacity_litres=500,
        level_litres=500,
    )
    report = waterfx.quality_report(conn, as_of="2026-03-01")
    assert report["attention_count"] == 1
    assert report["attention"][0]["tank_code"] == "TANK2"
    assert report["attention"][0]["state"] == "missing"
    assert report["due_soon_count"] == 0
    # Q1 expires 2022-03-27: due soon within 7 days of 2022-03-21,
    # expired by 2022-03-30 (3 days overdue).
    report = waterfx.quality_report(conn, as_of="2026-03-21")
    assert report["due_soon_count"] == 1
    assert report["due_soon"][0]["days_until_expiry"] == 6
    report = waterfx.quality_report(conn, as_of="2026-03-30")
    states = {entry["tank_code"]: entry for entry in report["attention"]}
    assert states["TANK1"]["state"] == "expired"
    assert states["TANK1"]["days_overdue"] == 3
    # A failing latest test needs attention even before expiry.
    waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q2",
        tank_code="TANK2",
        tested_on="2026-03-01",
        tested_by="Ada Operator",
        cfu_per_litre=5000,
        temperature_c_x10=185,
    )
    report = waterfx.quality_report(conn, as_of="2026-03-02")
    states = {entry["tank_code"]: entry for entry in report["attention"]}
    assert states["TANK2"]["state"] == "failing"


# ------------------------------------------------------------------- dosing


def test_dosing_concentration_bands_and_cost(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # 4 ml chlorine in 2000 litres is exactly 2.00 ppm, in band.
    made = waterfx.add_dosing(
        conn,
        ACTOR,
        code="d1",
        tank_code="TANK1",
        chemical="chlorine",
        dose_ml=4,
        dosed_on="2026-02-26",
        dosed_by="Ada Operator",
        cost_cents=250,
    )
    assert made["tank_volume_litres"] == 2000
    assert made["concentration_ppm_x100"] == 200
    assert made["band_state"] == "in_band"
    assert made["in_band"] is True
    # The snapshot survives later level changes.
    waterfx.drain_tank(conn, ACTOR, "TANK1", litres=1000)
    assert waterfx.list_dosing(conn, tank_code="TANK1")[0]["tank_volume_litres"] == 2000
    # 1 ml in the remaining 1000 litres is 1.00 ppm, band floor.
    made = waterfx.add_dosing(
        conn,
        ACTOR,
        code="d2",
        tank_code="TANK1",
        chemical="chlorine",
        dose_ml=1,
        dosed_on="2026-02-27",
        dosed_by="Ada Operator",
        cost_cents=100,
    )
    assert made["concentration_ppm_x100"] == 100
    assert made["in_band"] is True
    # 10 ml in 1000 litres is 10.00 ppm, above the chlorine band.
    made = waterfx.add_dosing(
        conn,
        ACTOR,
        code="d3",
        tank_code="TANK1",
        chemical="chlorine",
        dose_ml=10,
        dosed_on="2026-02-28",
        dosed_by="Ada Operator",
        cost_cents=100,
    )
    assert made["concentration_ppm_x100"] == 1000
    assert made["band_state"] == "above_band"
    # ph_adjuster has no house band.
    made = waterfx.add_dosing(
        conn,
        ACTOR,
        code="d4",
        tank_code="TANK1",
        chemical="ph_adjuster",
        dose_ml=50,
        dosed_on="2026-02-28",
        dosed_by="Ada Operator",
    )
    assert made["band_state"] == "no_band"
    assert made["in_band"] is None
    assert waterfx.get_tank(conn, "TANK1")["dosing_cost_cents"] == 450
    assert len(waterfx.list_dosing(conn, chemical="chlorine")) == 3
    waterfx.drain_tank(conn, ACTOR, "TANK1", litres=1000)
    with pytest.raises(StateError) as exc:
        waterfx.add_dosing(
            conn,
            ACTOR,
            code="d5",
            tank_code="TANK1",
            chemical="chlorine",
            dose_ml=1,
            dosed_on="2026-03-01",
            dosed_by="Ada Operator",
        )
    assert exc.value.code == "water_tank_empty"


# ------------------------------------------------------------------- checks


def test_performance_readiness_checks(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    fleet(conn)
    approved_plan(conn)
    report = waterfx.performance_readiness(conn, "PLAN1", performances["evening"])
    assert report["ready"] is False
    assert blocker_codes(report).count("check_missing") == 6
    for kind in waterfx.CHECK_KINDS:
        waterfx.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plan_code="PLAN1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Ben Operator",
            performance_id=performances["evening"],
        )
    report = waterfx.performance_readiness(conn, "PLAN1", performances["evening"])
    assert report["ready"] is True
    assert report["blockers"] == []
    assert len(report["checks"]) == 6
    # Checks for another production prove nothing here.
    with pytest.raises(ValidationError) as exc:
        waterfx.add_check(
            conn,
            ACTOR,
            code="chk-x",
            plan_code="PLAN1",
            kind="slip_test",
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Ben Operator",
            performance_id=performances["other"],
        )
    assert exc.value.code == "performance_plan_mismatch"
    with pytest.raises(ValidationError) as exc:
        waterfx.performance_readiness(conn, "PLAN1", performances["other"])
    assert exc.value.code == "performance_plan_mismatch"
    assert len(waterfx.list_checks(conn, plan_code="PLAN1", result="pass")) == 6


def test_failing_check_drops_approval_and_latest_governs(
    conn: sqlite3.Connection,
) -> None:
    performances = house(conn)
    fleet(conn)
    approved_plan(conn)
    for kind in waterfx.CHECK_KINDS:
        waterfx.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plan_code="PLAN1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Ben Operator",
            performance_id=performances["evening"],
        )
    made = waterfx.add_check(
        conn,
        ACTOR,
        code="chk-slip-2",
        plan_code="PLAN1",
        kind="slip_test",
        result="fail",
        checked_at="2026-03-02T18:30",
        checked_by="Ben Operator",
        performance_id=performances["evening"],
    )
    assert made["dropped_approval"] is True
    assert made["plan_status"] == "risk_assessed"
    report = waterfx.performance_readiness(conn, "PLAN1", performances["evening"])
    assert "check_failing" in blocker_codes(report)
    assert "plan_not_approved" in blocker_codes(report)
    # Re-approve, then a later passing slip test governs.
    waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-02", approver="Mia Manager")
    waterfx.add_check(
        conn,
        ACTOR,
        code="chk-slip-3",
        plan_code="PLAN1",
        kind="slip_test",
        result="pass",
        checked_at="2026-03-02T18:45",
        checked_by="Ben Operator",
        performance_id=performances["evening"],
    )
    assert waterfx.performance_readiness(conn, "PLAN1", performances["evening"])["ready"] is True


# -------------------------------------------------------------------- usage


def test_usage_cascade_and_report(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    fleet(conn)
    approved_plan(conn)
    made = waterfx.record_usage(
        conn,
        ACTOR,
        code="u1",
        plan_code="PLAN1",
        performance_id=performances["evening"],
        tank_code="TANK1",
        litres_used=270,
        recorded_on="2026-03-02",
    )
    # Refill at the plan's stated 2 cents per litre.
    assert made["refill_cost_cents"] == 540
    assert made["tank_level_before_litres"] == 2000
    assert made["tank_level_after_litres"] == 1730
    assert waterfx.get_tank(conn, "TANK1")["level_litres"] == 1730
    waterfx.fill_tank(conn, ACTOR, "TANK1", litres=270)
    assert waterfx.get_tank(conn, "TANK1")["level_litres"] == 2000
    waterfx.record_usage(
        conn,
        ACTOR,
        code="u2",
        plan_code="PLAN1",
        performance_id=performances["next"],
        tank_code="TANK1",
        litres_used=300,
        recorded_on="2026-03-03",
    )
    report = waterfx.usage_report(conn, production_code="HAMLET")
    assert report["total_litres_used"] == 570
    assert report["total_refill_cost_cents"] == 1140
    assert report["performance_count"] == 2
    assert report["by_plan"] == [
        {
            "code": "PLAN1",
            "performances": 2,
            "litres_used": 570,
            "refill_cost_cents": 1140,
        }
    ]
    assert report["by_production"][0]["code"] == "HAMLET"
    assert waterfx.get_plan(conn, "PLAN1")["usage_litres"] == 570
    assert len(waterfx.list_usage(conn, tank_code="TANK1")) == 2
    # One record per plan, performance and tank.
    with pytest.raises(ConflictError) as exc:
        waterfx.record_usage(
            conn,
            ACTOR,
            code="u3",
            plan_code="PLAN1",
            performance_id=performances["evening"],
            tank_code="TANK1",
            litres_used=10,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "water_usage_exists"


def test_usage_refusals(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    fleet(conn)
    rigged_plan(conn)
    with pytest.raises(StateError) as exc:
        waterfx.record_usage(
            conn,
            ACTOR,
            code="u1",
            plan_code="PLAN1",
            performance_id=performances["evening"],
            tank_code="TANK1",
            litres_used=10,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "water_plan_not_approved"
    waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    with pytest.raises(ValidationError) as exc:
        waterfx.record_usage(
            conn,
            ACTOR,
            code="u1",
            plan_code="PLAN1",
            performance_id=performances["other"],
            tank_code="TANK1",
            litres_used=10,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "performance_plan_mismatch"
    waterfx.add_tank(conn, ACTOR, code="tank2", name="Spare", capacity_litres=500, level_litres=500)
    with pytest.raises(ValidationError) as exc:
        waterfx.record_usage(
            conn,
            ACTOR,
            code="u1",
            plan_code="PLAN1",
            performance_id=performances["evening"],
            tank_code="TANK2",
            litres_used=10,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "usage_tank_not_in_plan"
    with pytest.raises(StateError) as exc:
        waterfx.record_usage(
            conn,
            ACTOR,
            code="u1",
            plan_code="PLAN1",
            performance_id=performances["evening"],
            tank_code="TANK1",
            litres_used=2001,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "water_tank_underflow"


# ---------------------------------------------------------------- incidents


def test_incident_lifecycle_and_blocking(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    with pytest.raises(ValidationError) as exc:
        waterfx.add_incident(
            conn,
            ACTOR,
            code="i0",
            reported_by="Ben Operator",
            severity="low",
            description="Unattached",
        )
    assert exc.value.code == "incident_unattached"
    made = waterfx.add_incident(
        conn,
        ACTOR,
        code="i1",
        reported_by="Ben Operator",
        severity="medium",
        description="Hose weeping at the rain bar",
        asset_kind="rig",
        asset_code="RAIN1",
    )
    assert made["status"] == "open"
    assert made["asset_kind"] == "rig"
    assert made["asset_code"] == "RAIN1"
    assert made["dropped_plans"] == []
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "open_incidents" in blocker_codes(report)
    assert waterfx.get_rig(conn, "RAIN1")["open_incident_count"] == 1
    assert waterfx.review_incident(conn, ACTOR, "I1")["status"] == "under_review"
    with pytest.raises(StateError) as exc:
        waterfx.review_incident(conn, ACTOR, "I1")
    assert exc.value.code == "no_change"
    # The reporter cannot resolve their own incident.
    with pytest.raises(StateError) as exc:
        waterfx.resolve_incident(
            conn, ACTOR, "I1", resolution="New hose", resolved_by="Ben Operator"
        )
    assert exc.value.code == "resolver_is_reporter"
    resolved = waterfx.resolve_incident(
        conn, ACTOR, "I1", resolution="New hose fitted", resolved_by="Ada Operator"
    )
    assert resolved["status"] == "resolved"
    assert waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    with pytest.raises(StateError) as exc:
        waterfx.resolve_incident(conn, ACTOR, "I1", resolution="Again")
    assert exc.value.code == "no_change"
    assert len(waterfx.list_incidents(conn, asset_kind="rig", asset_code="RAIN1")) == 1
    assert len(waterfx.list_incidents(conn, status="resolved")) == 1


def test_critical_incident_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    # Critical on the pump drops the plan whose rigs use it.
    made = waterfx.add_incident(
        conn,
        ACTOR,
        code="i-crit",
        reported_by="Ben Operator",
        severity="critical",
        description="Pump seal burst",
        asset_kind="pump",
        asset_code="PUMP1",
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert waterfx.get_plan(conn, "PLAN1")["status"] == "risk_assessed"
    waterfx.resolve_incident(
        conn, ACTOR, "I-CRIT", resolution="Seal replaced", resolved_by="Ada Operator"
    )
    waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    # Critical on the plan itself drops it too.
    made = waterfx.add_incident(
        conn,
        ACTOR,
        code="i-crit2",
        reported_by="Ben Operator",
        severity="critical",
        description="Performer slipped in standing water",
        plan_code="PLAN1",
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert waterfx.get_plan(conn, "PLAN1")["status"] == "risk_assessed"
    # Non-critical incidents block but do not drop.
    waterfx.resolve_incident(
        conn, ACTOR, "I-CRIT2", resolution="Floor re-textured", resolved_by="Ada Operator"
    )
    waterfx.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    made = waterfx.add_incident(
        conn,
        ACTOR,
        code="i-low",
        reported_by="Ben Operator",
        severity="low",
        description="Drip at a joint",
        plan_code="PLAN1",
    )
    assert made["dropped_plans"] == []
    assert waterfx.get_plan(conn, "PLAN1")["status"] == "approved"
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "open_incidents" in blocker_codes(report)


# -------------------------------------------------------------- maintenance


def test_maintenance_asset_down_and_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="pump",
        asset_code="PUMP1",
        kind="pump_service",
        scheduled_on="2026-03-05",
        cost_cents=10_000,
        technician="PumpWorks",
    )
    started = waterfx.start_maintenance(conn, ACTOR, "FIX1")
    assert started["status"] == "in_progress"
    assert started["pump_status"] == "maintenance"
    assert waterfx.get_pump(conn, "PUMP1")["status"] == "maintenance"
    with pytest.raises(StateError) as exc:
        waterfx.start_maintenance(conn, ACTOR, "FIX1")
    assert exc.value.code == "water_maintenance_not_scheduled"
    with pytest.raises(ValidationError) as exc:
        waterfx.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-04")
    assert exc.value.code == "maintenance_completed_early"
    done = waterfx.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-03-06", cost_cents=12_500
    )
    assert done["status"] == "done"
    assert done["pump_status"] == "active"
    pump = waterfx.get_pump(conn, "PUMP1")
    assert pump["maintenance_cost_cents"] == 12_500
    assert pump["maintenance_by_kind_cents"]["pump_service"] == 12_500
    # Bench work does not take the asset down.
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="insp1",
        asset_kind="tank",
        asset_code="TANK1",
        kind="inspection",
        scheduled_on="2026-03-07",
        cost_cents=5_000,
    )
    started = waterfx.start_maintenance(conn, ACTOR, "INSP1")
    assert started["tank_status"] == "active"
    waterfx.complete_maintenance(conn, ACTOR, "INSP1", completed_on="2026-03-07")
    assert waterfx.get_tank(conn, "TANK1")["maintenance_cost_cents"] == 5_000
    assert len(waterfx.list_maintenance(conn, status="done")) == 2
    assert len(waterfx.list_maintenance(conn, asset_kind="pump", asset_code="PUMP1")) == 1


def test_maintenance_overlap_and_cancel_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    for code, kind in (("fix1", "repair"), ("fix2", "seal_replacement")):
        waterfx.add_maintenance(
            conn,
            ACTOR,
            code=code,
            asset_kind="rig",
            asset_code="RAIN1",
            kind=kind,
            scheduled_on="2026-03-05",
        )
        waterfx.start_maintenance(conn, ACTOR, code)
    assert waterfx.get_rig(conn, "RAIN1")["status"] == "maintenance"
    # Finishing one of two running jobs keeps the rig down.
    waterfx.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-06")
    assert waterfx.get_rig(conn, "RAIN1")["status"] == "maintenance"
    # Cancelling the last running job releases it.
    cancelled = waterfx.cancel_maintenance(conn, ACTOR, "FIX2")
    assert cancelled["status"] == "cancelled"
    assert cancelled["rig_status"] == "active"
    with pytest.raises(StateError) as exc:
        waterfx.cancel_maintenance(conn, ACTOR, "FIX2")
    assert exc.value.code == "water_maintenance_not_cancellable"
    # Readiness blocks while a tank is down for repair.
    cues(conn)
    rigged = waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    assert rigged["status"] == "risk_assessed"
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="fix3",
        asset_kind="tank",
        asset_code="TANK1",
        kind="descale",
        scheduled_on="2026-03-08",
    )
    waterfx.start_maintenance(conn, ACTOR, "FIX3")
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "tank_not_active" in blocker_codes(report)
    # A maintenance tank may be drained but not filled.
    assert waterfx.drain_tank(conn, ACTOR, "TANK1", litres=100)["level_litres"] == 1900
    with pytest.raises(StateError) as exc:
        waterfx.fill_tank(conn, ACTOR, "TANK1", litres=100)
    assert exc.value.code == "water_tank_not_active"


# -------------------------------------------------------------------- hires


def test_hire_overlap_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    made = waterfx.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="pump",
        asset_code="PUMP1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    assert made["status"] == "booked"
    assert made["asset_code"] == "PUMP1"
    # Sharing a boundary day is an overlap.
    with pytest.raises(ConflictError) as exc:
        waterfx.add_hire(
            conn,
            ACTOR,
            code="h2",
            asset_kind="pump",
            asset_code="PUMP1",
            hirer="Other Theatre",
            starts_on="2026-04-03",
            ends_on="2026-04-05",
        )
    assert exc.value.code == "water_hire_overlap"
    # A different asset over the same window is fine.
    waterfx.add_hire(
        conn,
        ACTOR,
        code="h2",
        asset_kind="rig",
        asset_code="CURT1",
        hirer="Other Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    with pytest.raises(ValidationError) as exc:
        waterfx.add_hire(
            conn,
            ACTOR,
            code="h3",
            asset_kind="tank",
            asset_code="TANK1",
            hirer="Backwards",
            starts_on="2026-04-05",
            ends_on="2026-04-01",
        )
    assert exc.value.code == "hire_window"
    assert waterfx.hire_out(conn, ACTOR, "H1")["status"] == "out"
    with pytest.raises(StateError) as exc:
        waterfx.hire_cancel(conn, ACTOR, "H1")
    assert exc.value.code == "water_hire_not_booked"
    returned = waterfx.hire_return(conn, ACTOR, "H1", condition_in="worn")
    assert returned["status"] == "returned"
    assert returned["incident_code"] is None
    assert waterfx.hire_cancel(conn, ACTOR, "H2")["status"] == "cancelled"
    assert len(waterfx.list_hires(conn, status="returned")) == 1
    assert len(waterfx.list_hires(conn, asset_kind="pump", asset_code="PUMP1")) == 1


def test_hire_refusals_and_damaged_return(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    rigs(conn)
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="tank",
        asset_code="TANK1",
        kind="repair",
        scheduled_on="2026-03-05",
    )
    waterfx.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        waterfx.add_hire(
            conn,
            ACTOR,
            code="h0",
            asset_kind="tank",
            asset_code="TANK1",
            hirer="Rival",
            starts_on="2026-04-01",
            ends_on="2026-04-02",
        )
    assert exc.value.code == "water_tank_not_active"
    waterfx.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-03-06")
    waterfx.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="rig",
        asset_code="RAIN1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=50_000,
    )
    waterfx.hire_out(conn, ACTOR, "H1")
    returned = waterfx.hire_return(conn, ACTOR, "H1", condition_in="damaged")
    assert returned["incident_code"] == "INC-H1"
    assert returned["rig_status"] == "maintenance"
    incident = waterfx.list_incidents(conn, asset_kind="rig", asset_code="RAIN1")[0]
    assert incident["code"] == "INC-H1"
    assert incident["severity"] == "medium"
    assert incident["reported_by"] == ACTOR
    # Sam Stage reported it; somebody else resolves.
    with pytest.raises(StateError) as exc:
        waterfx.resolve_incident(conn, ACTOR, "INC-H1", resolution="Fixed")
    assert exc.value.code == "resolver_is_reporter"
    waterfx.resolve_incident(
        conn, ACTOR, "INC-H1", resolution="Nozzles replaced", resolved_by="Ada Operator"
    )


def test_readiness_asset_on_hire_blocks(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    waterfx.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="tank",
        asset_code="TANK1",
        hirer="Rival Theatre",
        starts_on="2026-03-01",
        ends_on="2026-03-05",
    )
    # Booked but not out: no block. Out over the date: block.
    assert waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    waterfx.hire_out(conn, ACTOR, "H1")
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "tank_on_hire" in blocker_codes(report)
    assert waterfx.readiness(conn, "PLAN1", as_of="2026-03-06")["ready"] is True


# ------------------------------------------------------- readiness warnings


def test_readiness_warnings(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Ben's certification expires 2022-03-20 (19 days after the
    # gate date); floor limit 2.5 kg/m2 against a 2.25 peak load.
    plan(conn, operator_code="BEN", floor_limit_kg_m2_x10=25)
    rigs(conn)
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="RAIN1",
        sequence=1,
        description="Heavy rain",
        flow_l_min=70,
        duration_seconds=120,
        start_offset_seconds=0,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="CURT1",
        sequence=2,
        description="Curtain duet",
        flow_l_min=40,
        duration_seconds=180,
        start_offset_seconds=60,
    )
    waterfx.add_cue(
        conn,
        ACTOR,
        plan_code="PLAN1",
        rig_code="RAIN1",
        sequence=3,
        description="Final drizzle",
        flow_l_min=30,
        duration_seconds=60,
        start_offset_seconds=300,
    )
    waterfx.add_quality_test(
        conn,
        ACTOR,
        code="q2",
        tank_code="TANK1",
        tested_on="2026-02-26",
        tested_by="Ben Operator",
        cfu_per_litre=150,
        temperature_c_x10=190,
    )
    # 1 ml chlorine in 2000 litres is 0.50 ppm: below the band.
    waterfx.add_dosing(
        conn,
        ACTOR,
        code="d1",
        tank_code="TANK1",
        chemical="chlorine",
        dose_ml=1,
        dosed_on="2026-02-26",
        dosed_by="Ben Operator",
        cost_cents=100,
    )
    waterfx.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["peak_standing_ml"] == 180_000
    assert report["floor_load_kg_m2_x100"] == 225
    codes = warning_codes(report)
    assert "operator_certification_expiring" in codes
    assert "cue_near_rig_max" in codes  # 70 of 80 L/min
    assert "pump_flow_near_limit" in codes  # 110 of 120 L/min
    assert "floor_load_near_limit" in codes  # 2.25 of 2.50 kg/m2
    assert "quality_cfu_warning" in codes
    assert "temperature_near_danger_band" in codes
    assert "dosing_out_of_band" in codes


def test_readiness_tank_volume_warning_and_low_level(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    # Level 400: available 300 litres against 270 demand (>80%),
    # and the level is exactly 20% -- not yet low.
    waterfx.drain_tank(conn, ACTOR, "TANK1", litres=1600)
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    assert "tank_volume_near_available" in warning_codes(report)
    assert "tank_level_low" not in warning_codes(report)
    # Level 350: available 250 < 270 demand blocks, level low warns.
    waterfx.drain_tank(conn, ACTOR, "TANK1", litres=50)
    report = waterfx.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "insufficient_tank_volume" in blocker_codes(report)
    assert "tank_level_low" in warning_codes(report)


# ------------------------------------------------------------------- digest


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    performances = house(conn)
    fleet(conn)
    approved_plan(conn)
    waterfx.add_dosing(
        conn,
        ACTOR,
        code="d1",
        tank_code="TANK1",
        chemical="chlorine",
        dose_ml=4,
        dosed_on="2026-02-26",
        dosed_by="Ada Operator",
        cost_cents=250,
    )
    waterfx.add_dosing(
        conn,
        ACTOR,
        code="d2",
        tank_code="TANK1",
        chemical="biocide",
        dose_ml=100,
        dosed_on="2026-02-26",
        dosed_by="Ada Operator",
        cost_cents=750,
    )
    waterfx.record_usage(
        conn,
        ACTOR,
        code="u1",
        plan_code="PLAN1",
        performance_id=performances["evening"],
        tank_code="TANK1",
        litres_used=270,
        recorded_on="2026-03-02",
    )
    waterfx.fill_tank(conn, ACTOR, "TANK1", litres=270)
    waterfx.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="pump",
        asset_code="PUMP1",
        kind="pump_service",
        scheduled_on="2026-02-01",
        cost_cents=10_000,
    )
    waterfx.start_maintenance(conn, ACTOR, "FIX1")
    waterfx.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-02-02", cost_cents=12_500)
    waterfx.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="rig",
        asset_code="CURT1",
        hirer="Rival Theatre",
        starts_on="2026-02-20",
        ends_on="2026-02-25",
        fee_cents=40_000,
        deposit_cents=100_000,
    )
    waterfx.hire_out(conn, ACTOR, "H1")
    waterfx.add_incident(
        conn,
        ACTOR,
        code="i1",
        reported_by="Ben Operator",
        severity="high",
        description="Curtain manifold dripping",
        plan_code="PLAN1",
    )
    digest = waterfx.digest(conn, as_of="2026-03-01")
    # Fleet: tank 300000 + pump 180000 + rigs 90000 + 70000.
    assert digest["fleet_value_cents"] == 640_000
    assert digest["fleet_count"] == 4
    assert digest["asset_counts"]["tank"]["active"] == 1
    assert digest["plan_counts"]["approved"] == 1
    assert digest["maintenance_spend_cents"] == 12_500
    assert digest["maintenance_by_asset_kind_cents"]["pump"] == 12_500
    assert digest["chemical_spend_cents"] == 1000
    assert digest["chemical_by_kind_cents"]["chlorine"] == 250
    assert digest["chemical_by_kind_cents"]["biocide"] == 750
    assert digest["usage_litres"] == 270
    assert digest["usage_cost_cents"] == 540
    assert digest["usage_performances"] == 1
    assert digest["open_incidents_by_severity"]["high"] == 1
    # Ben expires 2022-03-20, inside 30 days of 2022-03-01.
    assert digest["expiring_certification_count"] == 1
    assert digest["expiring_certifications"][0]["code"] == "OP-BEN"
    assert digest["expired_certification_count"] == 0
    assert digest["quality_attention_count"] == 0
    # Curtain hire out past 2022-02-25: 4 days overdue on 03-01,
    # and the approved plan is blocked by the open incident and
    # the hired-out rig.
    assert digest["hires_out_count"] == 1
    assert digest["overdue_hire_count"] == 1
    assert digest["overdue_hires"][0]["days_overdue"] == 4
    assert digest["live_hire_fee_cents"] == 40_000
    assert digest["live_hire_deposit_cents"] == 100_000
    assert digest["plans_not_ready_count"] == 1
    assert digest["approved_blocked_count"] == 1
    assert digest["attention_count"] == 2  # overdue hire + blocked plan


def test_digest_quiet_house(conn: sqlite3.Connection) -> None:
    house(conn)
    digest = waterfx.digest(conn, as_of="2026-03-01")
    assert digest["fleet_value_cents"] == 0
    assert digest["fleet_count"] == 0
    assert digest["plan_counts"] == {
        "draft": 0,
        "risk_assessed": 0,
        "approved": 0,
        "retired": 0,
    }
    assert digest["maintenance_spend_cents"] == 0
    assert digest["chemical_spend_cents"] == 0
    assert digest["usage_litres"] == 0
    assert digest["open_incident_count"] == 0
    assert digest["plans_not_ready_count"] == 0
    assert digest["attention_count"] == 0


# ------------------------------------------------------- migration / export


def test_migration_from_schema_88(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 88:
            break
        stamp = (
            "INSERT INTO schema_meta (key, value)"
            f" VALUES ('schema_version', '{number}')"
            " ON CONFLICT (key) DO UPDATE SET value = excluded.value;"
        )
        raw.executescript(f"BEGIN IMMEDIATE;\n{script}\n{stamp}\nCOMMIT;")
    raw.execute("INSERT INTO venues (code, name) VALUES ('GRAND', 'Grand')")
    raw.close()
    conn = connect(path)
    try:
        assert current_version(conn) == SCHEMA_VERSION >= 89
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert set(WATER_TABLES) <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_portability_tables(conn: sqlite3.Connection) -> None:
    assert set(WATER_TABLES) <= set(portability.EXPORT_TABLES)


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (("ada", "Ada Operator"), ("ben", "Ben Operator")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run("waterfx", "operator-add", "op-ada", "ada", "operator", "2026-01-01", "2027-01-01") == 0
    )
    assert (
        run(
            "waterfx",
            "tank-add",
            "tank1",
            "Main Reservoir",
            "2000",
            "--level-litres",
            "2000",
            "--purchase-cost",
            "3000.00",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "pump-add",
            "pump1",
            "Main Pump",
            "tank1",
            "120",
            "35",
            "--purchase-cost",
            "1800.00",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "quality-add",
            "q1",
            "tank1",
            "2026-02-25",
            "Ada Operator",
            "50",
            "185",
            "--lab",
            "City Water Lab",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "dosing-add",
            "d1",
            "tank1",
            "chlorine",
            "4",
            "2026-02-26",
            "Ada Operator",
            "--cost",
            "2.50",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "plan-add",
            "plan1",
            "hamlet",
            "Rain Ghost",
            "--stage-area-m2-x10",
            "800",
            "--floor-limit-kg-m2-x10",
            "150",
            "--drainage-l-min",
            "20",
            "--refill-cost-cents-per-litre",
            "2",
            "--operator",
            "ada",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "rig-add",
            "rain1",
            "plan1",
            "Rain Bar",
            "rain",
            "pump1",
            "tank1",
            "80",
            "--purchase-cost",
            "900.00",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "rig-add",
            "curt1",
            "plan1",
            "Water Curtain",
            "water_curtain",
            "pump1",
            "tank1",
            "60",
            "--purchase-cost",
            "700.00",
        )
        == 0
    )
    assert run("waterfx", "cue-add", "plan1", "rain1", "1", "Rain reveal", "60", "120") == 0
    assert (
        run(
            "waterfx",
            "cue-add",
            "plan1",
            "curt1",
            "2",
            "Curtain duet",
            "40",
            "180",
            "--start-offset-seconds",
            "60",
        )
        == 0
    )
    assert (
        run(
            "waterfx",
            "cue-add",
            "plan1",
            "rain1",
            "3",
            "Final drizzle",
            "30",
            "60",
            "--start-offset-seconds",
            "300",
        )
        == 0
    )
    assert run("waterfx", "plan-assess", "plan1", "2026-03-01") == 0
    assert run("waterfx", "readiness", "plan1", "2026-03-01") == 0
    # The actor is Sam Stage, not the operator: approval goes through.
    assert run("waterfx", "plan-approve", "plan1", "2026-03-01") == 0
    assert run("waterfx", "performance-readiness", "plan1", "1") == 1  # no checks yet
    for kind in waterfx.CHECK_KINDS:
        assert (
            run(
                "waterfx",
                "check-add",
                f"chk-{kind}",
                "plan1",
                kind,
                "pass",
                "2026-03-02T18:00",
                "Ben Operator",
                "--performance",
                "1",
            )
            == 0
        )
    assert run("waterfx", "performance-readiness", "plan1", "1") == 0
    assert run("waterfx", "usage-add", "u1", "plan1", "1", "tank1", "270", "2026-03-02") == 0
    assert run("waterfx", "tank-fill", "tank1", "270") == 0
    assert run("waterfx", "tank-drain", "tank1", "100") == 0
    assert run("waterfx", "tank-fill", "tank1", "100") == 0
    assert run("waterfx", "quality-report", "2026-03-01") == 0
    assert run("waterfx", "quality-report", "2026-04-01") == 1  # test expired
    assert run("waterfx", "usage-report", "--production", "hamlet") == 0
    assert run("waterfx", "digest", "2026-03-01") == 0
    assert run("waterfx", "digest", "2026-04-01") == 1  # quality attention
    capsys.readouterr()
    assert run("--json", "waterfx", "plan-show", "plan1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["cue_count"] == 3
    assert payload["total_volume_ml"] == 270_000
    assert payload["peak_standing_ml"] == 160_000
    assert payload["floor_load_kg_m2_x100"] == 200
    assert payload["usage_litres"] == 270
    assert run("--json", "waterfx", "tank-show", "tank1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["level_litres"] == 2000
    assert payload["available_litres"] == 1900
    assert payload["purchase_cost_cents"] == 300_000
    assert payload["dosing_cost_cents"] == 250
    for argv in (
        ("waterfx", "tanks"),
        ("waterfx", "pumps"),
        ("waterfx", "operators"),
        ("waterfx", "plans"),
        ("waterfx", "rigs", "--plan", "plan1"),
        ("waterfx", "cues", "--plan", "plan1"),
        ("waterfx", "quality", "--tank", "tank1"),
        ("waterfx", "dosing", "--tank", "tank1"),
        ("waterfx", "checks", "--plan", "plan1"),
        ("waterfx", "usage", "--plan", "plan1"),
        ("waterfx", "incidents"),
        ("waterfx", "maintenance"),
        ("waterfx", "hires"),
    ):
        assert run(*argv) == 0, argv
    assert run("waterfx", "tank-show", "nope") == 1
    assert run("waterfx", "tank-add", "x", "X", "0") == 2


def test_cli_incident_hire_and_cancel_paths(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Operator", "ada@example.com") == 0
    assert (
        run("waterfx", "tank-add", "tank1", "Main Reservoir", "2000", "--level-litres", "2000") == 0
    )
    assert run("waterfx", "pump-add", "pump1", "Main Pump", "tank1", "120", "35") == 0
    assert run("waterfx", "plan-add", "plan1", "hamlet", "Rain Ghost") == 0
    assert (
        run("waterfx", "rig-add", "rain1", "plan1", "Rain Bar", "rain", "pump1", "tank1", "80") == 0
    )
    assert (
        run(
            "waterfx",
            "hire-add",
            "h1",
            "rig",
            "rain1",
            "Rival Theatre",
            "2026-04-01",
            "2026-04-02",
            "--fee",
            "500.00",
            "--deposit",
            "1000.00",
        )
        == 0
    )
    assert run("waterfx", "hire-out", "h1") == 0
    assert run("waterfx", "hire-return", "h1", "damaged") == 0
    capsys.readouterr()
    assert run("--json", "waterfx", "incidents") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "INC-H1"
    assert payload[0]["severity"] == "medium"
    assert payload[0]["asset_code"] == "RAIN1"
    assert run("waterfx", "incident-review", "inc-h1") == 0
    # Sam Stage reported it (the actor); Ada resolves.
    assert run("waterfx", "incident-resolve", "inc-h1", "Nozzles replaced") == 1
    assert (
        run(
            "waterfx",
            "incident-resolve",
            "inc-h1",
            "Nozzles replaced",
            "--resolved-by",
            "Ada Operator",
        )
        == 0
    )
    assert run("waterfx", "maintenance-add", "fix1", "rig", "rain1", "repair", "2026-04-05") == 0
    assert run("waterfx", "maintenance-start", "fix1") == 0
    assert run("waterfx", "maintenance-complete", "fix1", "2026-04-06", "--cost", "125.00") == 0
    assert (
        run("waterfx", "maintenance-add", "fix2", "pump", "pump1", "inspection", "2026-04-07") == 0
    )
    assert run("waterfx", "maintenance-cancel", "fix2") == 0
    assert (
        run("waterfx", "operator-add", "op-ada", "ada", "operator", "2026-01-01", "2027-01-01") == 0
    )
    assert run("waterfx", "operator-suspend", "op-ada") == 0
    assert run("waterfx", "operator-reactivate", "op-ada", "2026-03-01") == 0
    assert run("waterfx", "plan-operator", "plan1", "ada", "--as-of", "2026-03-01") == 0
    assert run("waterfx", "plan-retire", "plan1") == 0
    assert run("waterfx", "rig-retire", "rain1") == 0
    assert run("waterfx", "pump-retire", "pump1") == 0
    assert run("waterfx", "tank-retire", "tank1") == 0
    capsys.readouterr()
    assert run("--json", "waterfx", "tanks") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"
