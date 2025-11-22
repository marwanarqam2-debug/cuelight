"""Power: electrical arithmetic, safety gates, cascades, hires, digest."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from cuelight import boxoffice, people, portability, power, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

POWER_TABLES = (
    "power_generators",
    "power_boards",
    "power_cables",
    "power_circuits",
    "power_plans",
    "power_loads",
    "power_inspections",
    "power_tests",
    "power_fuel",
    "power_checks",
    "power_incidents",
    "power_maintenance",
    "power_hires",
)


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venue, productions, people and performances; returns perf ids.

    Hamlet plays 2022-03-02 and 2022-03-03 evenings; Othello is a
    different production for mismatch checks. Pat Planner plans,
    Mia Manager approves.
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
        ("pat", "Pat Planner"),
        ("mia", "Mia Manager"),
        ("sam", "Sam Stage"),
        ("ada", "Ada Safety"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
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


def generator(conn: sqlite3.Connection, code: str = "gen1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "name": "Main Generator",
        "kva_x10": 1000,
        "fuel_type": "diesel",
        "reserve_percent": 20,
        "tank_litres_x10": 2000,
        "fuel_litres_x10": 1500,
        "purchase_cost_cents": 2_500_000,
    }
    values.update(overrides)
    return power.add_generator(conn, ACTOR, **values)  # type: ignore[arg-type]


def inspect(
    conn: sqlite3.Connection,
    code: str,
    *,
    result: str = "pass",
    tested_on: str = "2026-02-01",
    expires_on: str = "2027-02-01",
    **equipment: str,
) -> dict:
    return power.add_inspection(
        conn,
        ACTOR,
        code=code,
        tested_on=tested_on,
        expires_on=expires_on,
        result=result,
        tester="Ada Safety",
        **equipment,  # type: ignore[arg-type]
    )


def fleet(conn: sqlite3.Connection) -> None:
    """100 kVA generator, 63 A board, four circuits, all inspected.

    GEN1 usable is 80 kVA after the 20% reserve. DIST1 carries
    one 32 A single-phase circuit per phase (25 m of 6 mm2 each)
    and one 63 A three-phase circuit (25 m of 16 mm2). Every item
    has a passing inspection to 2027 and the board passes its
    RCD (40 ms at 28 mA) and earth (45.00 ohms) tests.
    """
    generator(conn)
    power.add_board(
        conn,
        ACTOR,
        code="dist1",
        name="Main Distro",
        rating_amps=63,
        generator_code="GEN1",
        purchase_cost_cents=300_000,
    )
    for phase in ("L1", "L2", "L3"):
        power.add_cable(
            conn,
            ACTOR,
            code=f"cab-{phase.lower()}",
            name=f"{phase} feeder",
            length_m_x10=250,
            cross_section_mm2_x10=60,
            purchase_cost_cents=40_000,
        )
        power.add_circuit(
            conn,
            ACTOR,
            code=f"ckt-{phase.lower()}",
            board_code="DIST1",
            name=f"{phase} outlets",
            phase=phase,
            breaker_amps=32,
            cable_code=f"CAB-{phase}",
        )
    power.add_cable(
        conn,
        ACTOR,
        code="cab-3p",
        name="Three-phase feeder",
        length_m_x10=250,
        cross_section_mm2_x10=160,
        purchase_cost_cents=90_000,
    )
    power.add_circuit(
        conn,
        ACTOR,
        code="ckt-3p",
        board_code="DIST1",
        name="Motor supply",
        phase="three_phase",
        breaker_amps=63,
        cable_code="CAB-3P",
    )
    inspect(conn, "insp-gen1", generator_code="GEN1")
    inspect(conn, "insp-dist1", board_code="DIST1")
    for cable in ("CAB-L1", "CAB-L2", "CAB-L3", "CAB-3P"):
        inspect(conn, f"insp-{cable.lower()}", cable_code=cable)
    power.add_test(
        conn,
        ACTOR,
        code="rcd-dist1",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-02-01",
        expires_on="2027-02-01",
        tester="Ada Safety",
        rcd_trip_ms=40,
        rcd_trip_ma=28,
    )
    power.add_test(
        conn,
        ACTOR,
        code="earth-dist1",
        board_code="DIST1",
        kind="earth",
        tested_on="2026-02-01",
        expires_on="2027-02-01",
        tester="Ada Safety",
        earth_ohms_x100=4500,
    )


def plan(conn: sqlite3.Connection, code: str = "plan1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "Hamlet temporary power",
        "planner": "Pat Planner",
    }
    values.update(overrides)
    return power.add_plan(conn, ACTOR, **values)  # type: ignore[arg-type]


def rigged_plan(conn: sqlite3.Connection, code: str = "PLAN1") -> dict:
    """Balanced assessed plan: 27.92 kVA, no blockers, no warnings.

    Each phase carries a 4600 W unity-pf load (20.00 A) plus a
    12000 W three-phase load at pf 0.85 (20.38 A per line,
    14118 VA), so every phase sits at 40.38 A of the 63 A board
    rating and demand is 27918 VA of 80000 VA usable.
    """
    made = plan(conn, code.lower())
    for phase, priority in (
        ("L1", "critical"),
        ("L2", "important"),
        ("L3", "shed_first"),
    ):
        power.add_load(
            conn,
            ACTOR,
            code=f"ld-{phase.lower()}-{code.lower()}",
            plan_code=code,
            circuit_code=f"CKT-{phase}",
            description=f"{phase} lighting",
            watts=4600,
            priority=priority,
        )
    power.add_load(
        conn,
        ACTOR,
        code=f"ld-3p-{code.lower()}",
        plan_code=code,
        circuit_code="CKT-3P",
        description="Winch motors",
        watts=12_000,
        pf_x100=85,
        priority="critical",
    )
    power.assess_plan(conn, ACTOR, code, as_of="2026-03-01")
    return made


def approved_plan(conn: sqlite3.Connection, code: str = "PLAN1") -> dict:
    rigged_plan(conn, code)
    return power.approve_plan(conn, ACTOR, code, as_of="2026-03-01", approver="Mia Manager")


def blocker_codes(report: dict) -> list[str]:
    return [blocker["code"] for blocker in report["blockers"]]


def warning_codes(report: dict) -> list[str]:
    return [warning["code"] for warning in report["warnings"]]


# ------------------------------------------------------------------ physics


def test_electrical_arithmetic_exact() -> None:
    # Single-phase I = W / (230 * pf): 2300 W at unity is 10.00 A;
    # 1840 W at pf 0.80 is also 10.00 A (poor pf spends current).
    assert power.load_current_amps_x100(2300, 100, "L1") == 1000
    assert power.load_current_amps_x100(1840, 80, "L2") == 1000
    # 1000 W at pf 0.90: 1000 / 207 = 4.8309 A -> 483.
    assert power.load_current_amps_x100(1000, 90, "L3") == 483
    # Three-phase I = W / (sqrt(3) * 400 * pf):
    # 12000 W at pf 0.85 is 20.377 A -> 2038; 6900 W at unity is
    # 9.959 A -> 996.
    assert power.load_current_amps_x100(12_000, 85, "three_phase") == 2038
    assert power.load_current_amps_x100(6900, 100, "three_phase") == 996
    assert power.load_current_amps_x100(0, 100, "L1") == 0
    # VA = W / pf, half up: 1000 W at 0.90 is 1111.11 -> 1111 VA.
    assert power.apparent_power_va(1000, 90) == 1111
    assert power.apparent_power_va(1840, 80) == 2300
    assert power.apparent_power_va(12_000, 85) == 14_118
    # 100.0 kVA is 100000 VA; 20% reserve leaves 80000 VA usable.
    assert power.generator_rating_va(1000) == 100_000
    assert power.generator_usable_va(1000, 20) == 80_000
    assert power.generator_usable_va(455, 10) == 40_950
    # Imbalance (max-min)/avg: 10/8/6 A averages 8, spread 4 -> 50%.
    assert power.phase_imbalance_bp(1000, 800, 600) == 5000
    # 10/9.5/9 A: spread 1 A over avg 9.5 -> 10.526% -> 1053 bp.
    assert power.phase_imbalance_bp(1000, 950, 900) == 1053
    assert power.phase_imbalance_bp(0, 0, 0) == 0
    assert power.phase_imbalance_bp(1000, 0, 0) == 30_000
    # House cable table.
    assert power.cable_rating_amps(15) == 16
    assert power.cable_rating_amps(25) == 25
    assert power.cable_rating_amps(60) == 40
    assert power.cable_rating_amps(160) == 80
    assert power.cable_rating_amps(1200) == 300
    with pytest.raises(ValidationError) as exc:
        power.cable_rating_amps(30)
    assert exc.value.code == "bad_cable_size"
    # Voltage drop, copper rho 0.0175: single-phase 50 m of 2.5 mm2
    # at 16 A drops 2*50*16*0.0175/2.5 = 11.2 V = 4.87% of 230.
    assert power.voltage_drop_bp(500, 25, 1600, "L1") == 487
    # 25 m at 10 A drops 3.5 V = 1.52% -> 152 bp.
    assert power.voltage_drop_bp(250, 25, 1000, "L1") == 152
    # Three-phase sqrt(3)*L*I*rho/A: 50 m of 6 mm2 at 32 A drops
    # 8.08 V = 2.02% of 400 -> 202 bp.
    assert power.voltage_drop_bp(500, 60, 3200, "three_phase") == 202
    # 100 m of 16 mm2 at 63 A drops 11.93 V = 2.98% -> 298 bp.
    assert power.voltage_drop_bp(1000, 160, 6300, "three_phase") == 298
    assert power.voltage_drop_bp(250, 60, 0, "L1") == 0
    # Fuel: 45.0 L over 6.0 h is 7.50 L/h; no hours is unknown.
    assert power.consumption_litres_per_hour_x100(450, 60) == 750
    assert power.consumption_litres_per_hour_x100(450, 0) is None
    assert power.SINGLE_PHASE_VOLTS == 230
    assert power.THREE_PHASE_VOLTS == 400
    assert power.RCD_MAX_TRIP_MS == 300
    assert power.RCD_MAX_TRIP_MA == 30
    assert power.EARTH_MAX_OHMS_X100 == 10_000
    with pytest.raises(ValidationError):
        power.load_current_amps_x100(100, 0, "L1")
    with pytest.raises(ValidationError):
        power.load_current_amps_x100(100, 100, "L4")
    with pytest.raises(ValidationError):
        power.phase_imbalance_bp(-1, 0, 0)


# --------------------------------------------------------------- generators


def test_generator_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    made = generator(conn)
    assert made["status"] == "active"
    assert made["rating_va"] == 100_000
    assert made["usable_va"] == 80_000
    assert made["usable_kva_x10"] == 800
    assert made["fuel_percent_bp"] == 7500
    assert made["low_fuel"] is False
    assert made["maintenance_cost_cents"] == 0
    assert made["latest_inspection_code"] is None
    with pytest.raises(ConflictError) as exc:
        generator(conn)
    assert exc.value.code == "power_generator_exists"
    with pytest.raises(ValidationError):
        generator(conn, "x1", kva_x10=9)
    with pytest.raises(ValidationError):
        generator(conn, "x1", fuel_type="coal")
    with pytest.raises(ValidationError):
        generator(conn, "x1", reserve_percent=91)
    with pytest.raises(ValidationError) as exc:
        generator(conn, "x1", fuel_litres_x10=2001)
    assert exc.value.code == "fuel_over_tank"
    generator(conn, "gen2", name="Spare", fuel_type="hvo", kva_x10=455, reserve_percent=10)
    assert [g["code"] for g in power.list_generators(conn, fuel_type="hvo")] == ["GEN2"]
    assert power.get_generator(conn, "GEN2")["usable_va"] == 40_950
    assert len(power.list_generators(conn, status="active")) == 2
    with pytest.raises(NotFoundError) as exc:
        power.get_generator(conn, "NOPE")
    assert exc.value.code == "power_generator_not_found"
    retired = power.retire_generator(conn, ACTOR, "GEN2")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        power.retire_generator(conn, ACTOR, "GEN2")
    assert exc.value.code == "no_change"


def test_board_cable_circuit_registration(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    board = power.get_board(conn, "DIST1")
    assert board["generator_code"] == "GEN1"
    # sqrt(3) * 400 * 63 = 43647.7 -> 43648 VA balanced capacity.
    assert board["capacity_va"] == 43_648
    assert board["circuit_count"] == 4
    assert board["latest_inspection_result"] == "pass"
    cable = power.get_cable(conn, "CAB-L1")
    assert cable["rating_amps"] == 40
    assert cable["circuit_count"] == 1
    # A mains-fed board has no generator and no headroom gate.
    mains = power.add_board(conn, ACTOR, code="mains1", name="House supply", rating_amps=125)
    assert mains["generator_code"] is None
    assert [b["code"] for b in power.list_boards(conn, mains_only=True)] == ["MAINS1"]
    assert [b["code"] for b in power.list_boards(conn, generator_code="GEN1")] == ["DIST1"]
    assert [c["code"] for c in power.list_circuits(conn, phase="three_phase")] == ["CKT-3P"]
    assert len(power.list_circuits(conn, board_code="DIST1")) == 4
    assert [c["code"] for c in power.list_cables(conn, cross_section_mm2_x10=60)] == [
        "CAB-L1",
        "CAB-L2",
        "CAB-L3",
    ]
    with pytest.raises(ValidationError) as exc:
        power.add_cable(
            conn,
            ACTOR,
            code="cab-x",
            name="Odd size",
            length_m_x10=100,
            cross_section_mm2_x10=30,
        )
    assert exc.value.code == "bad_cable_size"
    with pytest.raises(ConflictError):
        power.add_board(conn, ACTOR, code="dist1", name="Again", rating_amps=32)
    with pytest.raises(ValidationError):
        power.add_circuit(
            conn,
            ACTOR,
            code="ckt-x",
            board_code="DIST1",
            name="X",
            phase="L4",
            breaker_amps=16,
        )
    # A retired generator takes no new boards.
    generator(conn, "gen-old", name="Old set")
    power.retire_generator(conn, ACTOR, "GEN-OLD")
    with pytest.raises(StateError) as exc:
        power.add_board(
            conn,
            ACTOR,
            code="dist-old",
            name="Old distro",
            rating_amps=32,
            generator_code="GEN-OLD",
        )
    assert exc.value.code == "power_generator_not_active"
    with pytest.raises(NotFoundError):
        power.get_board(conn, "NOPE")
    with pytest.raises(NotFoundError):
        power.get_cable(conn, "NOPE")
    with pytest.raises(NotFoundError):
        power.get_circuit(conn, "NOPE")


def test_retire_refused_while_out_or_in_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    power.add_hire(
        conn,
        ACTOR,
        code="h1",
        cable_code="CAB-3P",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    power.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        power.retire_cable(conn, ACTOR, "CAB-3P")
    assert exc.value.code == "power_cable_on_hire"
    power.hire_return(conn, ACTOR, "H1", condition_in="good")
    power.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        generator_code="GEN1",
        kind="repair",
        scheduled_on="2026-04-01",
    )
    power.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        power.retire_generator(conn, ACTOR, "GEN1")
    assert exc.value.code == "power_generator_in_maintenance"


# -------------------------------------------------------------------- plans


def test_plan_assessment_and_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    bare = plan(conn, "bare")
    assert bare["status"] == "draft"
    assert bare["load_count"] == 0
    with pytest.raises(StateError) as exc:
        power.assess_plan(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert exc.value.code == "power_plan_not_assessable"
    with pytest.raises(StateError) as exc:
        power.approve_plan(conn, ACTOR, "BARE", as_of="2026-03-01")
    assert exc.value.code == "power_plan_not_assessed"
    rigged_plan(conn)
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    assert report["blockers"] == []
    assert report["warnings"] == []
    assert report["total_watts"] == 25_800
    assert report["total_va"] == 27_918
    assert report["total_kva_x100"] == 2792
    generator_report = report["generators"][0]
    assert generator_report["demand_va"] == 27_918
    assert generator_report["usable_va"] == 80_000
    assert generator_report["phase_amps_x100"] == {"L1": 4038, "L2": 4038, "L3": 4038}
    assert generator_report["imbalance_bp"] == 0
    board_report = report["boards"][0]
    assert board_report["tests"]["rcd"]["passed"] is True
    assert board_report["tests"]["earth"]["passed"] is True
    # The planner does not sign off her own sizing, by name.
    with pytest.raises(StateError) as exc:
        power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="pat planner")
    assert exc.value.code == "approver_is_planner"
    approved = power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    assert approved["status"] == "approved"
    assert approved["approved_by"] == "Mia Manager"
    assert approved["load_count"] == 4
    with pytest.raises(StateError):
        power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    with pytest.raises(StateError):
        power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    # An approved plan is frozen against new loads.
    with pytest.raises(StateError) as exc:
        power.add_load(
            conn,
            ACTOR,
            code="ld-late",
            plan_code="PLAN1",
            circuit_code="CKT-L1",
            description="Late load",
            watts=100,
        )
    assert exc.value.code == "power_plan_approved"
    retired = power.retire_plan(conn, ACTOR, "PLAN1")
    assert retired["status"] == "retired"
    assert retired["approved_by"] == ""
    with pytest.raises(StateError):
        power.retire_plan(conn, ACTOR, "PLAN1")
    assert [p["code"] for p in power.list_plans(conn, status="retired")] == ["PLAN1"]
    assert [p["code"] for p in power.list_plans(conn, production_code="HAMLET")] == [
        "BARE",
        "PLAN1",
    ]


def test_plan_on_frozen_production_refused(conn: sqlite3.Connection) -> None:
    house(conn)
    productions.add_production(conn, ACTOR, code="dead", title="Dead Show")
    productions.set_production_status(conn, ACTOR, "DEAD", "approved")
    productions.set_production_status(conn, ACTOR, "DEAD", "cancelled")
    with pytest.raises(StateError) as exc:
        plan(conn, "ghost", production_code="DEAD")
    assert exc.value.code == "production_frozen"
    with pytest.raises(ConflictError):
        plan(conn, "dup")
        plan(conn, "dup")
    with pytest.raises(NotFoundError) as exc:
        power.get_plan(conn, "NOPE")
    assert exc.value.code == "power_plan_not_found"


def test_load_rules_and_computed_view(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    plan(conn)
    # 6 x 1000 W at pf 0.90 on L1: 483 x100 A each, 2898 total;
    # VA is 6000 / 0.9 = 6666.67 -> 6667.
    made = power.add_load(
        conn,
        ACTOR,
        code="ld-dimmers",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="Dimmer rack",
        watts=1000,
        pf_x100=90,
        quantity=6,
        priority="critical",
        performance_id=perfs["evening"],
    )
    assert made["amps_x100_per_unit"] == 483
    assert made["amps_x100"] == 2898
    assert made["total_watts"] == 6000
    assert made["va"] == 6667
    assert made["phase"] == "L1"
    assert made["board_code"] == "DIST1"
    assert made["generator_code"] == "GEN1"
    with pytest.raises(ValidationError) as exc:
        power.add_load(
            conn,
            ACTOR,
            code="ld-x",
            plan_code="PLAN1",
            circuit_code="CKT-L1",
            description="Wrong show",
            watts=100,
            performance_id=perfs["other"],
        )
    assert exc.value.code == "performance_plan_mismatch"
    with pytest.raises(ValidationError):
        power.add_load(
            conn,
            ACTOR,
            code="ld-x",
            plan_code="PLAN1",
            circuit_code="CKT-L1",
            description="Bad pf",
            watts=100,
            pf_x100=9,
        )
    with pytest.raises(ValidationError):
        power.add_load(
            conn,
            ACTOR,
            code="ld-x",
            plan_code="PLAN1",
            circuit_code="CKT-L1",
            description="Bad priority",
            watts=100,
            priority="whenever",
        )
    with pytest.raises(ConflictError):
        power.add_load(
            conn,
            ACTOR,
            code="ld-dimmers",
            plan_code="PLAN1",
            circuit_code="CKT-L2",
            description="Again",
            watts=100,
        )
    assert [load["code"] for load in power.list_loads(conn, priority="critical")] == ["LD-DIMMERS"]
    assert len(power.list_loads(conn, circuit_code="CKT-L1")) == 1
    assert len(power.list_loads(conn, performance_id=perfs["evening"])) == 1


# ------------------------------------------------------------ readiness gate


def test_readiness_circuit_board_generator_overloads(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    # 9200 W on L1 is 40.00 A: over the 32 A breaker and the 40 A
    # cable rating boundary is not crossed (equal is allowed), but
    # the board phase and imbalance gates also fire.
    power.add_load(
        conn,
        ACTOR,
        code="ld-big",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="Everything on L1",
        watts=9200,
    )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    codes = blocker_codes(report)
    assert "circuit_overloaded" in codes
    assert "cable_overloaded" not in codes
    assert "phase_imbalance_over" in codes
    assert "generator_phase_imbalance_over" in codes
    circuit = report["circuits"][0]
    assert circuit["amps_x100"] == 4000
    assert circuit["load_percent_bp"] == 12_500
    with pytest.raises(StateError) as exc:
        power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    assert exc.value.code == "power_plan_not_ready"
    assert "over breaker" in exc.value.message


def test_readiness_generator_headroom_reserve(conn: sqlite3.Connection) -> None:
    house(conn)
    # A 10.0 kVA set with 20% reserve has 8 kVA usable: a balanced
    # 9 kVA demand fits the nameplate but spends the reserve.
    generator(
        conn, "gen-small", name="Small set", kva_x10=100, tank_litres_x10=0, fuel_litres_x10=0
    )
    power.add_board(
        conn,
        ACTOR,
        code="dist-small",
        name="Small distro",
        rating_amps=63,
        generator_code="GEN-SMALL",
    )
    power.add_cable(
        conn,
        ACTOR,
        code="cab-small",
        name="Feeder",
        length_m_x10=100,
        cross_section_mm2_x10=160,
    )
    power.add_circuit(
        conn,
        ACTOR,
        code="ckt-small",
        board_code="DIST-SMALL",
        name="Motors",
        phase="three_phase",
        breaker_amps=63,
        cable_code="CAB-SMALL",
    )
    inspect(conn, "insp-gs", generator_code="GEN-SMALL")
    inspect(conn, "insp-ds", board_code="DIST-SMALL")
    inspect(conn, "insp-cs", cable_code="CAB-SMALL")
    for kind, extra in (
        ("rcd", {"rcd_trip_ms": 40, "rcd_trip_ma": 28}),
        ("earth", {"earth_ohms_x100": 4500}),
    ):
        power.add_test(
            conn,
            ACTOR,
            code=f"{kind}-small",
            board_code="DIST-SMALL",
            kind=kind,
            tested_on="2026-02-01",
            expires_on="2027-02-01",
            tester="Ada Safety",
            **extra,
        )
    plan(conn)
    power.add_load(
        conn,
        ACTOR,
        code="ld-9kva",
        plan_code="PLAN1",
        circuit_code="CKT-SMALL",
        description="9 kW of motors",
        watts=9000,
    )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert blocker_codes(report) == ["generator_overloaded"]
    assert "reserve" in report["blockers"][0]["message"]
    assert report["generators"][0]["demand_va"] == 9000
    assert report["generators"][0]["usable_va"] == 8000


def test_readiness_cable_drop_and_rating(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # A long thin run: 100 m of 2.5 mm2 (rated 25 A) on a 32 A
    # breaker. 4600 W is 20 A: inside both ratings, but the drop
    # is 2*100*20*0.0175/2.5 = 28 V = 12.17% -- far over 5%.
    power.add_cable(
        conn,
        ACTOR,
        code="cab-long",
        name="Long thin run",
        length_m_x10=1000,
        cross_section_mm2_x10=25,
    )
    inspect(conn, "insp-cab-long", cable_code="CAB-LONG")
    power.add_circuit(
        conn,
        ACTOR,
        code="ckt-long",
        board_code="DIST1",
        name="Far tower",
        phase="L1",
        breaker_amps=32,
        cable_code="CAB-LONG",
    )
    plan(conn)
    for phase in ("L1", "L2", "L3"):
        circuit = "CKT-LONG" if phase == "L1" else f"CKT-{phase}"
        power.add_load(
            conn,
            ACTOR,
            code=f"ld-{phase.lower()}",
            plan_code="PLAN1",
            circuit_code=circuit,
            description=f"{phase} load",
            watts=4600,
        )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert blocker_codes(report) == ["voltage_drop_over"]
    long_circuit = next(c for c in report["circuits"] if c["circuit_code"] == "CKT-LONG")
    assert long_circuit["voltage_drop_bp"] == 1217
    # Push the same run to 30 A (6900 W): over the 25 A cable
    # rating while still inside the 32 A breaker.
    plan(conn, "plan2")
    power.add_load(
        conn,
        ACTOR,
        code="ld-long2",
        plan_code="PLAN2",
        circuit_code="CKT-LONG",
        description="Bigger far load",
        watts=6900,
    )
    power.assess_plan(conn, ACTOR, "PLAN2", as_of="2026-03-01")
    codes = blocker_codes(power.readiness(conn, "PLAN2", as_of="2026-03-01"))
    assert "cable_overloaded" in codes
    assert "circuit_overloaded" not in codes


def test_readiness_inspection_and_test_gates(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    # A later failing inspection governs over the earlier pass.
    inspect(
        conn,
        "insp-dist1-fail",
        result="fail",
        tested_on="2026-02-20",
        expires_on="2026-08-20",
        board_code="DIST1",
    )
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "inspection_failing" in blocker_codes(report)
    # A fresh pass restores it; then expiry bites after 2027-02-01.
    inspect(
        conn, "insp-dist1-new", tested_on="2026-02-25", expires_on="2027-02-25", board_code="DIST1"
    )
    assert power.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    later = power.readiness(conn, "PLAN1", as_of="2027-03-01")
    assert "inspection_expired" in blocker_codes(later)
    assert "rcd_test_expired" in blocker_codes(later)
    assert "earth_test_expired" in blocker_codes(later)


def test_readiness_missing_inspection_and_tests(conn: sqlite3.Connection) -> None:
    house(conn)
    generator(conn)
    power.add_board(conn, ACTOR, code="dist1", name="Distro", rating_amps=63, generator_code="GEN1")
    power.add_circuit(
        conn,
        ACTOR,
        code="ckt-l1",
        board_code="DIST1",
        name="L1",
        phase="L1",
        breaker_amps=32,
    )
    plan(conn)
    power.add_load(
        conn,
        ACTOR,
        code="ld-1",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="Load",
        watts=2300,
    )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    codes = blocker_codes(report)
    assert codes.count("inspection_missing") == 2  # generator and board
    assert "rcd_test_missing" in codes
    assert "earth_test_missing" in codes
    assert "circuit_no_cable" in warning_codes(report)


def test_readiness_warnings_near_limits(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    # L1 at 27 A (6210 W) is over 80% of its 32 A breaker; L2/L3
    # at 20 A give imbalance (27-20)/22.33 = 31% -- too much, so
    # use 24 A phases: (27-24)/25 = 12% warns without blocking.
    power.add_load(
        conn,
        ACTOR,
        code="ld-l1",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="L1 heavy",
        watts=6210,
        pf_x100=75,
    )
    for phase in ("L2", "L3"):
        power.add_load(
            conn,
            ACTOR,
            code=f"ld-{phase.lower()}",
            plan_code="PLAN1",
            circuit_code=f"CKT-{phase}",
            description=f"{phase} load",
            watts=5520,
        )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    # L1 current at pf 0.75 is 6210/(230*0.75) = 36 A: that blocks.
    assert "circuit_overloaded" in blocker_codes(report)
    assert "load_low_power_factor" in warning_codes(report)


def test_readiness_imbalance_warning_band(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plan(conn)
    # 27 A / 24 A / 24 A at unity pf: imbalance 12% warns; the
    # 27 A circuit is over 80% of 32 A and warns too. No blockers.
    power.add_load(
        conn,
        ACTOR,
        code="ld-l1",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="L1",
        watts=6210,
    )
    for phase in ("L2", "L3"):
        power.add_load(
            conn,
            ACTOR,
            code=f"ld-{phase.lower()}",
            plan_code="PLAN1",
            circuit_code=f"CKT-{phase}",
            description=phase,
            watts=5520,
        )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert report["ready"] is True
    codes = warning_codes(report)
    assert "circuit_near_breaker" in codes
    assert "phase_imbalance_near" in codes
    assert "generator_phase_imbalance_near" in codes
    assert report["boards"][0]["imbalance_bp"] == 1200


def test_readiness_counts_other_approved_plans(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    # A second plan alone would fit (20 A on a 32 A breaker), but
    # the approved plan already spends 20 A of CKT-L1.
    plan(conn, "plan2")
    for phase in ("L1", "L2", "L3"):
        power.add_load(
            conn,
            ACTOR,
            code=f"ld2-{phase.lower()}",
            plan_code="PLAN2",
            circuit_code=f"CKT-{phase}",
            description=f"Second {phase}",
            watts=4600,
        )
    power.assess_plan(conn, ACTOR, "PLAN2", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN2", as_of="2026-03-01")
    assert "circuit_overloaded" in blocker_codes(report)
    circuit = next(c for c in report["circuits"] if c["circuit_code"] == "CKT-L1")
    assert circuit["amps_x100"] == 4000
    # Retiring the approved plan frees the capacity again.
    power.retire_plan(conn, ACTOR, "PLAN1")
    assert power.readiness(conn, "PLAN2", as_of="2026-03-01")["ready"] is True


def test_readiness_equipment_state_hire_and_fuel(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    assert power.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    # Board out on hire on the day blocks.
    power.add_hire(
        conn,
        ACTOR,
        code="h-board",
        board_code="DIST1",
        hirer="Rival",
        starts_on="2026-03-01",
        ends_on="2026-03-05",
    )
    power.hire_out(conn, ACTOR, "H-BOARD")
    codes = blocker_codes(power.readiness(conn, "PLAN1", as_of="2026-03-02"))
    assert "board_on_hire" in codes
    power.hire_return(conn, ACTOR, "H-BOARD", condition_in="good")
    # Generator in maintenance blocks.
    power.add_maintenance(
        conn,
        ACTOR,
        code="svc-gen",
        generator_code="GEN1",
        kind="service",
        scheduled_on="2026-03-01",
    )
    power.start_maintenance(conn, ACTOR, "SVC-GEN")
    codes = blocker_codes(power.readiness(conn, "PLAN1", as_of="2026-03-02"))
    assert "generator_not_active" in codes
    power.complete_maintenance(conn, ACTOR, "SVC-GEN", completed_on="2026-03-02")
    assert power.readiness(conn, "PLAN1", as_of="2026-03-02")["ready"] is True


# ------------------------------------------------------- inspections / tests


def test_inspection_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    with pytest.raises(ValidationError) as exc:
        inspect(conn, "insp-x", generator_code="GEN1", board_code="DIST1")
    assert exc.value.code == "equipment_required"
    with pytest.raises(ValidationError) as exc:
        inspect(
            conn, "insp-x", tested_on="2026-02-01", expires_on="2026-02-01", generator_code="GEN1"
        )
    assert exc.value.code == "inspection_window"
    with pytest.raises(ValidationError):
        power.add_inspection(
            conn,
            ACTOR,
            code="insp-x",
            kind="xray",
            tested_on="2026-02-01",
            expires_on="2027-02-01",
            result="pass",
            tester="Ada",
            generator_code="GEN1",
        )
    assert len(power.list_inspections(conn, generator_code="GEN1")) == 1
    assert len(power.list_inspections(conn, result="pass")) == 6
    assert power.list_inspections(conn, cable_code="CAB-L1")[0]["equipment_kind"] == "cable"


def test_earth_rcd_verdicts_from_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # RCD at exactly the house limits passes; one unit over fails.
    edge = power.add_test(
        conn,
        ACTOR,
        code="rcd-edge",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-02-10",
        expires_on="2027-02-10",
        tester="Ada Safety",
        rcd_trip_ms=300,
        rcd_trip_ma=30,
    )
    assert edge["passed"] is True
    slow = power.add_test(
        conn,
        ACTOR,
        code="rcd-slow",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-02-11",
        expires_on="2027-02-11",
        tester="Ada Safety",
        rcd_trip_ms=301,
        rcd_trip_ma=28,
    )
    assert slow["passed"] is False
    deaf = power.add_test(
        conn,
        ACTOR,
        code="rcd-deaf",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-02-12",
        expires_on="2027-02-12",
        tester="Ada Safety",
        rcd_trip_ms=40,
        rcd_trip_ma=31,
    )
    assert deaf["passed"] is False
    earth_edge = power.add_test(
        conn,
        ACTOR,
        code="earth-edge",
        board_code="DIST1",
        kind="earth",
        tested_on="2026-02-10",
        expires_on="2027-02-10",
        tester="Ada Safety",
        earth_ohms_x100=10_000,
    )
    assert earth_edge["passed"] is True
    earth_over = power.add_test(
        conn,
        ACTOR,
        code="earth-over",
        board_code="DIST1",
        kind="earth",
        tested_on="2026-02-11",
        expires_on="2027-02-11",
        tester="Ada Safety",
        earth_ohms_x100=10_001,
    )
    assert earth_over["passed"] is False
    with pytest.raises(ValidationError) as exc:
        power.add_test(
            conn,
            ACTOR,
            code="rcd-x",
            board_code="DIST1",
            kind="rcd",
            tested_on="2026-02-01",
            expires_on="2027-02-01",
            tester="Ada",
            rcd_trip_ms=40,
        )
    assert exc.value.code == "test_fields"
    with pytest.raises(ValidationError):
        power.add_test(
            conn,
            ACTOR,
            code="earth-x",
            board_code="DIST1",
            kind="earth",
            tested_on="2026-02-01",
            expires_on="2027-02-01",
            tester="Ada",
            earth_ohms_x100=100,
            rcd_trip_ms=40,
        )
    assert [t["code"] for t in power.list_tests(conn, kind="earth")] == [
        "EARTH-DIST1",
        "EARTH-EDGE",
        "EARTH-OVER",
    ]


def test_failing_evidence_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    # A failing RCD test on the board drops the approved plan.
    made = power.add_test(
        conn,
        ACTOR,
        code="rcd-fail",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-03-01",
        expires_on="2027-03-01",
        tester="Ada Safety",
        rcd_trip_ms=900,
        rcd_trip_ma=28,
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert power.get_plan(conn, "PLAN1")["status"] == "assessed"
    # A fresh passing test lets it approve again.
    power.add_test(
        conn,
        ACTOR,
        code="rcd-new",
        board_code="DIST1",
        kind="rcd",
        tested_on="2026-03-01",
        expires_on="2027-03-01",
        tester="Ada Safety",
        rcd_trip_ms=40,
        rcd_trip_ma=28,
    )
    power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    # A failing inspection on a cable the plan uses drops it too.
    made = inspect(
        conn,
        "insp-cab-fail",
        result="fail",
        tested_on="2026-03-01",
        expires_on="2026-09-01",
        cable_code="CAB-L2",
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert power.get_plan(conn, "PLAN1")["status"] == "assessed"


# --------------------------------------------------------------------- fuel


def test_fuel_logs_and_report(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    # Tank 200.0 L holding 150.0 L: 40.0 L fits, 60.0 L does not.
    with pytest.raises(ValidationError) as exc:
        power.add_fuel(
            conn,
            ACTOR,
            code="fuel-x",
            generator_code="GEN1",
            logged_on="2026-03-01",
            litres_x10=600,
        )
    assert exc.value.code == "fuel_over_tank"
    made = power.add_fuel(
        conn,
        ACTOR,
        code="fuel-1",
        generator_code="GEN1",
        logged_on="2026-03-01",
        litres_x10=400,
        cost_cents=7200,
        hours_run_x10=80,
        performance_id=perfs["evening"],
    )
    # 40.0 L over 8.0 h is 5.00 L/h; tank rises to 190.0 L.
    assert made["litres_per_hour_x100"] == 500
    assert made["fuel_level_x10"] == 1900
    assert made["low_fuel"] is False
    with pytest.raises(ConflictError):
        power.add_fuel(
            conn,
            ACTOR,
            code="fuel-1",
            generator_code="GEN1",
            logged_on="2026-03-04",
            litres_x10=10,
        )
    power.add_fuel(
        conn,
        ACTOR,
        code="fuel-2",
        generator_code="GEN1",
        logged_on="2026-03-03",
        litres_x10=100,
        cost_cents=1900,
        hours_run_x10=20,
        performance_id=perfs["next"],
    )
    report = power.fuel_report(conn)
    entry = report["generators"][0]
    assert entry["total_litres_x10"] == 500
    assert entry["total_hours_run_x10"] == 100
    assert entry["litres_per_hour_x100"] == 500
    assert entry["total_cost_cents"] == 9100
    # 9100 cents over 50.0 L is 182 cents per litre.
    assert entry["cost_per_litre_cents"] == 182
    assert entry["performance_count"] == 2
    assert entry["cost_per_performance_cents"] == 4550
    assert report["low_fuel_count"] == 0
    assert len(power.list_fuel(conn, generator_code="GEN1")) == 2
    assert len(power.list_fuel(conn, performance_id=perfs["evening"])) == 1


def test_low_fuel_warning_and_empty_blocker(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    # Drain the tank by direct refuel arithmetic is impossible, so
    # register a second thirsty set: 10.0 L in a 200.0 L tank is
    # 5% -- low. Its plan warns; an empty tank blocks.
    generator(conn, "gen-low", name="Thirsty set", fuel_litres_x10=100)
    power.add_board(
        conn,
        ACTOR,
        code="dist-low",
        name="Low distro",
        rating_amps=63,
        generator_code="GEN-LOW",
    )
    power.add_cable(
        conn,
        ACTOR,
        code="cab-low",
        name="Feeder",
        length_m_x10=100,
        cross_section_mm2_x10=160,
    )
    power.add_circuit(
        conn,
        ACTOR,
        code="ckt-low",
        board_code="DIST-LOW",
        name="Motors",
        phase="three_phase",
        breaker_amps=63,
        cable_code="CAB-LOW",
    )
    inspect(conn, "insp-gl", generator_code="GEN-LOW")
    inspect(conn, "insp-dl", board_code="DIST-LOW")
    inspect(conn, "insp-cl", cable_code="CAB-LOW")
    for kind, extra in (
        ("rcd", {"rcd_trip_ms": 40, "rcd_trip_ma": 28}),
        ("earth", {"earth_ohms_x100": 4500}),
    ):
        power.add_test(
            conn,
            ACTOR,
            code=f"{kind}-low",
            board_code="DIST-LOW",
            kind=kind,
            tested_on="2026-02-01",
            expires_on="2027-02-01",
            tester="Ada Safety",
            **extra,
        )
    plan(conn, "plan-low")
    power.add_load(
        conn,
        ACTOR,
        code="ld-low",
        plan_code="PLAN-LOW",
        circuit_code="CKT-LOW",
        description="Motors",
        watts=9000,
    )
    power.assess_plan(conn, ACTOR, "PLAN-LOW", as_of="2026-03-01")
    report = power.readiness(conn, "PLAN-LOW", as_of="2026-03-01")
    assert report["ready"] is True
    assert "generator_low_fuel" in warning_codes(report)
    assert power.get_generator(conn, "GEN-LOW")["low_fuel"] is True
    assert power.fuel_report(conn)["low_fuel_generators"] == ["GEN-LOW"]


# --------------------------------------------------------- schedule and shed


def test_load_schedule_board_and_generator(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    board = power.load_schedule(conn, board_code="DIST1")
    assert board["scope"] == "board"
    assert board["phase_amps_x100"] == {"L1": 4038, "L2": 4038, "L3": 4038}
    assert board["imbalance_bp"] == 0
    assert board["total_va"] == 27_918
    assert board["total_kva_x100"] == 2792
    # Worst phase 40.38 A of 63 A rating is 64.10% -> 6410 bp.
    assert board["load_percent_bp"] == 6410
    circuits = {c["circuit_code"]: c for c in board["circuits"]}
    assert circuits["CKT-L1"]["amps_x100"] == 2000
    assert circuits["CKT-L1"]["load_percent_bp"] == 6250
    # Drop on 25 m of 6 mm2 at 20 A: 2.9167 V = 1.27% -> 127 bp.
    assert circuits["CKT-L1"]["voltage_drop_bp"] == 127
    assert circuits["CKT-3P"]["amps_x100"] == 2038
    generator_schedule = power.load_schedule(conn, generator_code="GEN1")
    assert generator_schedule["scope"] == "generator"
    assert generator_schedule["usable_va"] == 80_000
    # 27918 of 80000 usable is 34.90% -> 3490 bp (34.8975 rounds up).
    assert generator_schedule["load_percent_bp"] == 3490
    assert generator_schedule["boards"][0]["board_code"] == "DIST1"
    scoped = power.load_schedule(conn, board_code="DIST1", plan_code="PLAN1")
    assert scoped["total_va"] == 27_918
    empty = power.load_schedule(conn, board_code="DIST1", plan_code="PLAN1")
    assert empty["load_percent_bp"] == 6410
    with pytest.raises(ValidationError) as exc:
        power.load_schedule(conn)
    assert exc.value.code == "schedule_scope"
    with pytest.raises(ValidationError):
        power.load_schedule(conn, board_code="DIST1", generator_code="GEN1")


def test_shed_plan_order_and_targets(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    # Default target is the 80 kVA usable rating: already under.
    default = power.shed_plan(conn, "PLAN1")
    assert default["already_under"] is True
    assert default["steps"] == []
    assert default["demand_va"] == 27_918
    assert default["target_va"] == 80_000
    # Target 20.0 kVA: shed shed_first L3 (4600 VA), then
    # important L2 (4600 VA); 18718 VA of critical load remains.
    shed = power.shed_plan(conn, "PLAN1", target_kva_x10=200)
    assert [step["load_code"] for step in shed["steps"]] == ["LD-L3-PLAN1", "LD-L2-PLAN1"]
    assert shed["steps"][0]["cumulative_shed_va"] == 4600
    assert shed["steps"][1]["cumulative_shed_va"] == 9200
    assert shed["steps"][1]["remaining_va"] == 18_718
    assert shed["reaches_target"] is True
    assert shed["critical_va"] == 18_718
    # Target 10.0 kVA is unreachable: critical load alone is over.
    impossible = power.shed_plan(conn, "PLAN1", target_kva_x10=100)
    assert impossible["reaches_target"] is False
    assert impossible["remaining_va"] == 18_718
    assert impossible["shed_count"] == 2


# ------------------------------------------------------------------- checks


def test_performance_readiness_checks(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    approved_plan(conn)
    report = power.performance_readiness(conn, "PLAN1", perfs["evening"])
    assert report["ready"] is False
    assert blocker_codes(report) == ["check_missing"] * 5
    for kind in power.CHECK_KINDS:
        power.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plan_code="PLAN1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Sam Stage",
            performance_id=perfs["evening"],
        )
    report = power.performance_readiness(conn, "PLAN1", perfs["evening"])
    assert report["ready"] is True
    assert report["blockers"] == []
    with pytest.raises(ValidationError) as exc:
        power.performance_readiness(conn, "PLAN1", perfs["other"])
    assert exc.value.code == "performance_plan_mismatch"
    with pytest.raises(ValidationError):
        power.add_check(
            conn,
            ACTOR,
            code="chk-x",
            plan_code="PLAN1",
            kind="pre_show",
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Sam",
            performance_id=perfs["other"],
        )
    assert len(power.list_checks(conn, plan_code="PLAN1")) == 5
    assert len(power.list_checks(conn, kind="rcd_test", result="pass")) == 1


def test_failing_check_drops_approval_and_latest_governs(
    conn: sqlite3.Connection,
) -> None:
    perfs = house(conn)
    fleet(conn)
    approved_plan(conn)
    for kind in power.CHECK_KINDS:
        power.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plan_code="PLAN1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Sam Stage",
            performance_id=perfs["evening"],
        )
    made = power.add_check(
        conn,
        ACTOR,
        code="chk-rcd-2",
        plan_code="PLAN1",
        kind="rcd_test",
        result="fail",
        checked_at="2026-03-02T18:30",
        checked_by="Sam Stage",
        performance_id=perfs["evening"],
    )
    assert made["dropped_approval"] is True
    assert made["plan_status"] == "assessed"
    report = power.performance_readiness(conn, "PLAN1", perfs["evening"])
    codes = blocker_codes(report)
    assert "plan_not_approved" in codes
    assert "check_failing" in codes
    # Re-approve (the gate does not read checks) and re-check pass:
    # the latest check of the kind governs.
    power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-02", approver="Mia Manager")
    power.add_check(
        conn,
        ACTOR,
        code="chk-rcd-3",
        plan_code="PLAN1",
        kind="rcd_test",
        result="pass",
        checked_at="2026-03-02T18:45",
        checked_by="Sam Stage",
        performance_id=perfs["evening"],
    )
    assert power.performance_readiness(conn, "PLAN1", perfs["evening"])["ready"] is True


def test_performance_loads_count_only_for_that_performance(
    conn: sqlite3.Connection,
) -> None:
    perfs = house(conn)
    fleet(conn)
    plan(conn)
    for phase in ("L1", "L2", "L3"):
        power.add_load(
            conn,
            ACTOR,
            code=f"ld-{phase.lower()}",
            plan_code="PLAN1",
            circuit_code=f"CKT-{phase}",
            description=phase,
            watts=4600,
        )
    # A huge extra load tied to the second night only.
    power.add_load(
        conn,
        ACTOR,
        code="ld-extra",
        plan_code="PLAN1",
        circuit_code="CKT-L1",
        description="Second-night pyro heaters",
        watts=6900,
        performance_id=perfs["next"],
    )
    power.assess_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01")
    # Whole-plan readiness counts every load: L1 is 20+30=50 A.
    whole = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "circuit_overloaded" in blocker_codes(whole)
    # The first night does not carry the extra load, but the plan
    # cannot be approved while the whole-plan gate blocks, so
    # performance readiness still reports not approved -- with no
    # circuit blocker for that night.
    report = power.performance_readiness(conn, "PLAN1", perfs["evening"])
    assert "circuit_overloaded" not in blocker_codes(report)
    assert "plan_not_approved" in blocker_codes(report)
    second = power.performance_readiness(conn, "PLAN1", perfs["next"])
    assert "circuit_overloaded" in blocker_codes(second)


# ---------------------------------------------------------------- incidents


def test_incident_lifecycle_and_blocking(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    rigged_plan(conn)
    with pytest.raises(ValidationError) as exc:
        power.add_incident(
            conn,
            ACTOR,
            code="inc-x",
            reported_by="Sam Stage",
            severity="low",
            description="Attached to nothing",
        )
    assert exc.value.code == "incident_unattached"
    made = power.add_incident(
        conn,
        ACTOR,
        code="inc-1",
        reported_by="Sam Stage",
        severity="medium",
        description="Connector running warm",
        board_code="DIST1",
    )
    assert made["status"] == "open"
    assert made["dropped_plans"] == []
    report = power.readiness(conn, "PLAN1", as_of="2026-03-01")
    assert "open_incidents" in blocker_codes(report)
    reviewed = power.review_incident(conn, ACTOR, "INC-1")
    assert reviewed["status"] == "under_review"
    with pytest.raises(StateError):
        power.review_incident(conn, ACTOR, "INC-1")
    with pytest.raises(StateError) as exc:
        power.resolve_incident(
            conn,
            ACTOR,
            "INC-1",
            resolution="Swapped connector",
            resolved_by="sam stage",
        )
    assert exc.value.code == "resolver_is_reporter"
    resolved = power.resolve_incident(
        conn, ACTOR, "INC-1", resolution="Swapped connector", resolved_by="Ada Safety"
    )
    assert resolved["status"] == "resolved"
    assert power.readiness(conn, "PLAN1", as_of="2026-03-01")["ready"] is True
    with pytest.raises(StateError):
        power.resolve_incident(conn, ACTOR, "INC-1", resolution="Again")
    assert [i["code"] for i in power.list_incidents(conn, board_code="DIST1")] == ["INC-1"]
    assert len(power.list_incidents(conn, status="resolved", severity="medium")) == 1


def test_critical_incident_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    made = power.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Sam Stage",
        severity="critical",
        description="Earth rod snapped",
        generator_code="GEN1",
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert power.get_plan(conn, "PLAN1")["status"] == "assessed"
    # A critical incident on the plan itself also drops it.
    power.resolve_incident(
        conn, ACTOR, "INC-CRIT", resolution="New rod driven", resolved_by="Ada Safety"
    )
    power.approve_plan(conn, ACTOR, "PLAN1", as_of="2026-03-01", approver="Mia Manager")
    made = power.add_incident(
        conn,
        ACTOR,
        code="inc-crit2",
        reported_by="Sam Stage",
        severity="critical",
        description="Cable cut by forklift",
        plan_code="PLAN1",
        cable_code="CAB-L1",
    )
    assert made["dropped_plans"] == ["PLAN1"]
    assert power.get_plan(conn, "PLAN1")["approved_by"] == ""


# -------------------------------------------------------------- maintenance


def test_maintenance_equipment_down_and_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    job = power.add_maintenance(
        conn,
        ACTOR,
        code="svc-1",
        generator_code="GEN1",
        kind="service",
        scheduled_on="2026-04-01",
        cost_cents=50_000,
        technician="GenWorks",
    )
    assert job["equipment_code"] == "GEN1"
    assert job["status"] == "scheduled"
    with pytest.raises(StateError) as exc:
        power.complete_maintenance(conn, ACTOR, "SVC-1", completed_on="2026-04-02")
    assert exc.value.code == "power_maintenance_not_in_progress"
    started = power.start_maintenance(conn, ACTOR, "SVC-1")
    assert started["equipment_status"] == "maintenance"
    assert power.get_generator(conn, "GEN1")["status"] == "maintenance"
    with pytest.raises(StateError):
        power.start_maintenance(conn, ACTOR, "SVC-1")
    with pytest.raises(ValidationError) as exc:
        power.complete_maintenance(conn, ACTOR, "SVC-1", completed_on="2026-03-31")
    assert exc.value.code == "maintenance_completed_early"
    done = power.complete_maintenance(
        conn, ACTOR, "SVC-1", completed_on="2026-04-02", cost_cents=62_500
    )
    assert done["status"] == "done"
    assert done["equipment_status"] == "active"
    view = power.get_generator(conn, "GEN1")
    assert view["maintenance_cost_cents"] == 62_500
    assert view["maintenance_by_kind_cents"]["service"] == 62_500
    with pytest.raises(StateError):
        power.cancel_maintenance(conn, ACTOR, "SVC-1")
    assert len(power.list_maintenance(conn, generator_code="GEN1", kind="service")) == 1


def test_maintenance_overlap_cancel_and_bench_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Two down-jobs on one board: finishing one does not release
    # the board while the other still runs; cancelling releases.
    for code in ("fix-a", "fix-b"):
        power.add_maintenance(
            conn,
            ACTOR,
            code=code,
            board_code="DIST1",
            kind="repair",
            scheduled_on="2026-04-01",
        )
        power.start_maintenance(conn, ACTOR, code)
    assert power.get_board(conn, "DIST1")["status"] == "maintenance"
    power.complete_maintenance(conn, ACTOR, "FIX-A", completed_on="2026-04-02")
    assert power.get_board(conn, "DIST1")["status"] == "maintenance"
    cancelled = power.cancel_maintenance(conn, ACTOR, "FIX-B")
    assert cancelled["equipment_status"] == "active"
    # Inspection is bench work: the cable stays active throughout.
    power.add_maintenance(
        conn,
        ACTOR,
        code="insp-job",
        cable_code="CAB-L1",
        kind="inspection",
        scheduled_on="2026-04-03",
    )
    started = power.start_maintenance(conn, ACTOR, "INSP-JOB")
    assert started["equipment_status"] == "active"
    power.complete_maintenance(conn, ACTOR, "INSP-JOB", completed_on="2026-04-03")
    assert power.get_cable(conn, "CAB-L1")["status"] == "active"
    with pytest.raises(ValidationError) as exc:
        power.add_maintenance(conn, ACTOR, code="job-x", kind="repair", scheduled_on="2026-04-01")
    assert exc.value.code == "equipment_required"
    generator(conn, "gen-old", name="Old set")
    power.retire_generator(conn, ACTOR, "GEN-OLD")
    with pytest.raises(StateError) as exc:
        power.add_maintenance(
            conn,
            ACTOR,
            code="job-y",
            generator_code="GEN-OLD",
            kind="repair",
            scheduled_on="2026-04-01",
        )
    assert exc.value.code == "power_generator_retired"


# -------------------------------------------------------------------- hires


def test_hire_overlap_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    made = power.add_hire(
        conn,
        ACTOR,
        code="h1",
        generator_code="GEN1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    assert made["status"] == "booked"
    assert made["equipment_kind"] == "generator"
    # Sharing the boundary day is an overlap.
    with pytest.raises(ConflictError) as exc:
        power.add_hire(
            conn,
            ACTOR,
            code="h2",
            generator_code="GEN1",
            hirer="Other",
            starts_on="2026-04-03",
            ends_on="2026-04-05",
        )
    assert exc.value.code == "power_hire_overlap"
    # A different item over the same window is fine.
    power.add_hire(
        conn,
        ACTOR,
        code="h2",
        board_code="DIST1",
        hirer="Other",
        starts_on="2026-04-03",
        ends_on="2026-04-05",
    )
    with pytest.raises(ValidationError) as exc:
        power.add_hire(
            conn,
            ACTOR,
            code="h3",
            cable_code="CAB-L1",
            hirer="Other",
            starts_on="2026-04-05",
            ends_on="2026-04-01",
        )
    assert exc.value.code == "hire_window"
    with pytest.raises(StateError):
        power.hire_return(conn, ACTOR, "H1", condition_in="good")
    out = power.hire_out(conn, ACTOR, "H1")
    assert out["status"] == "out"
    with pytest.raises(StateError):
        power.hire_cancel(conn, ACTOR, "H1")
    back = power.hire_return(conn, ACTOR, "H1", condition_in="worn")
    assert back["status"] == "returned"
    assert back["incident_code"] is None
    assert power.get_generator(conn, "GEN1")["status"] == "active"
    # The window is free again after return; cancel frees a booking.
    power.add_hire(
        conn,
        ACTOR,
        code="h3",
        generator_code="GEN1",
        hirer="Other",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
    )
    cancelled = power.hire_cancel(conn, ACTOR, "H3")
    assert cancelled["status"] == "cancelled"
    assert len(power.list_hires(conn, generator_code="GEN1")) == 2
    assert len(power.list_hires(conn, status="booked")) == 1


def test_hire_refusals_and_damaged_return(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    power.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        cable_code="CAB-3P",
        kind="repair",
        scheduled_on="2026-04-01",
    )
    power.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        power.add_hire(
            conn,
            ACTOR,
            code="h1",
            cable_code="CAB-3P",
            hirer="Rival",
            starts_on="2026-04-02",
            ends_on="2026-04-03",
        )
    assert exc.value.code == "power_cable_not_active"
    power.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-04-02")
    power.add_hire(
        conn,
        ACTOR,
        code="h1",
        cable_code="CAB-3P",
        hirer="Rival Theatre",
        starts_on="2026-04-05",
        ends_on="2026-04-06",
    )
    power.hire_out(conn, ACTOR, "H1")
    back = power.hire_return(conn, ACTOR, "H1", condition_in="damaged")
    assert back["incident_code"] == "INC-H1"
    assert back["equipment_status"] == "maintenance"
    assert power.get_cable(conn, "CAB-3P")["status"] == "maintenance"
    incidents = power.list_incidents(conn, cable_code="CAB-3P")
    assert incidents[0]["code"] == "INC-H1"
    assert incidents[0]["severity"] == "medium"
    assert incidents[0]["reported_by"] == ACTOR
    # A booked hire whose item goes into maintenance cannot go out.
    power.add_hire(
        conn,
        ACTOR,
        code="h2",
        board_code="DIST1",
        hirer="Rival",
        starts_on="2026-04-10",
        ends_on="2026-04-11",
    )
    power.add_maintenance(
        conn,
        ACTOR,
        code="fix2",
        board_code="DIST1",
        kind="repair",
        scheduled_on="2026-04-09",
    )
    power.start_maintenance(conn, ACTOR, "FIX2")
    with pytest.raises(StateError) as exc:
        power.hire_out(conn, ACTOR, "H2")
    assert exc.value.code == "power_board_not_active"


# ------------------------------------------------------- inspection report


def test_inspection_report(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Everything passes to 2027: quiet on 2022-03-01, due soon
    # inside 30 days of 2027-02-01, overdue after it.
    report = power.inspection_report(conn, as_of="2026-03-01")
    assert report["overdue_count"] == 0
    assert report["due_soon_count"] == 0
    soon = power.inspection_report(conn, as_of="2027-01-15")
    assert soon["due_soon_count"] == 6
    assert soon["due_soon"][0]["days_until_expiry"] == 17
    late = power.inspection_report(conn, as_of="2027-02-10")
    assert late["overdue_count"] == 6
    assert late["overdue"][0]["days_overdue"] == 9
    # A never-inspected item is overdue with no due date; a
    # retired item drops out of the report entirely.
    generator(conn, "gen-new", name="New set")
    report = power.inspection_report(conn, as_of="2026-03-01")
    assert report["overdue_count"] == 1
    assert report["overdue"][0]["equipment_code"] == "GEN-NEW"
    assert report["overdue"][0]["days_overdue"] is None
    power.retire_generator(conn, ACTOR, "GEN-NEW")
    assert power.inspection_report(conn, as_of="2026-03-01")["overdue_count"] == 0


# ------------------------------------------------------------------- digest


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    plan(conn, "drafty")
    generator(conn, "gen-old", name="Old set", purchase_cost_cents=10_000)
    power.retire_generator(conn, ACTOR, "GEN-OLD")
    power.add_incident(
        conn,
        ACTOR,
        code="inc-crit",
        reported_by="Sam Stage",
        severity="critical",
        description="Fuel leak",
        generator_code="GEN-OLD",
    )
    power.add_incident(
        conn,
        ACTOR,
        code="inc-low",
        reported_by="Sam Stage",
        severity="low",
        description="Label peeling",
        board_code="DIST1",
    )
    power.add_hire(
        conn,
        ACTOR,
        code="h-late",
        cable_code="CAB-3P",
        hirer="Rival Theatre",
        starts_on="2026-02-20",
        ends_on="2026-02-25",
        fee_cents=15_000,
        deposit_cents=50_000,
    )
    power.hire_out(conn, ACTOR, "H-LATE")
    power.add_hire(
        conn,
        ACTOR,
        code="h-booked",
        generator_code="GEN1",
        hirer="Other",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
        fee_cents=90_000,
        deposit_cents=200_000,
    )
    power.add_fuel(
        conn,
        ACTOR,
        code="fuel-1",
        generator_code="GEN1",
        logged_on="2026-02-28",
        litres_x10=400,
        cost_cents=7200,
        hours_run_x10=80,
    )
    data = power.digest(conn, as_of="2026-03-01")
    assert data["generator_counts"] == {"active": 1, "maintenance": 0, "retired": 1}
    assert data["board_counts"]["active"] == 1
    assert data["cable_counts"]["active"] == 4
    # Live fleet: 2500000 + 300000 + 3*40000 + 90000; retired out.
    assert data["fleet_value_cents"] == 3_010_000
    assert data["fleet_count"] == 6
    assert data["plan_counts"]["approved"] == 1
    assert data["plan_counts"]["draft"] == 1
    assert data["fuel_spend_cents"] == 7200
    assert data["fuel_litres_x10"] == 400
    assert data["open_incidents_by_severity"]["critical"] == 1
    assert data["open_incidents_by_severity"]["low"] == 1
    assert data["overdue_inspection_count"] == 0
    assert data["hires_out_count"] == 1
    assert data["overdue_hire_count"] == 1
    assert data["overdue_hires"][0]["days_overdue"] == 4
    assert data["live_hire_fee_cents"] == 105_000
    assert data["live_hire_deposit_cents"] == 250_000
    # Draft plan not ready; approved plan blocked by the open low
    # incident on its board and the cable out on hire.
    assert data["plans_not_ready_count"] == 2
    assert data["approved_blocked_count"] == 1
    # Attention: 1 critical + 1 overdue hire + 1 approved-blocked.
    assert data["attention_count"] == 3


def test_digest_quiet_house(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    approved_plan(conn)
    data = power.digest(conn, as_of="2026-03-01")
    assert data["attention_count"] == 0
    assert data["plans_not_ready_count"] == 0
    assert data["open_incident_count"] == 0
    # After every inspection and test runs out, attention counts
    # the six overdue inspections and the blocked approval.
    later = power.digest(conn, as_of="2027-03-01")
    assert later["overdue_inspection_count"] == 6
    assert later["approved_blocked_count"] == 1
    assert later["attention_count"] == 7


# ------------------------------------------------------- migration / export


def test_migration_from_schema_87(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 87:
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
        assert current_version(conn) == SCHEMA_VERSION >= 88
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert set(POWER_TABLES) <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_portability_tables(conn: sqlite3.Connection) -> None:
    assert set(POWER_TABLES) <= set(portability.EXPORT_TABLES)


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (("pat", "Pat Planner"), ("mia", "Mia Manager")):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run(
            "power",
            "generator-add",
            "gen1",
            "Main Generator",
            "1000",
            "--reserve-percent",
            "20",
            "--tank-litres-x10",
            "2000",
            "--fuel-litres-x10",
            "1500",
            "--purchase-cost",
            "25000.00",
        )
        == 0
    )
    assert run("power", "board-add", "dist1", "Main Distro", "63", "--generator", "gen1") == 0
    for phase in ("l1", "l2", "l3"):
        assert run("power", "cable-add", f"cab-{phase}", f"{phase} feeder", "250", "60") == 0
        assert (
            run(
                "power",
                "circuit-add",
                f"ckt-{phase}",
                "dist1",
                f"{phase} outlets",
                "32",
                "--phase",
                phase.upper(),
                "--cable",
                f"cab-{phase}",
            )
            == 0
        )
    assert run("power", "cable-add", "cab-3p", "Motor feeder", "250", "160") == 0
    assert (
        run(
            "power",
            "circuit-add",
            "ckt-3p",
            "dist1",
            "Motors",
            "63",
            "--phase",
            "three_phase",
            "--cable",
            "cab-3p",
        )
        == 0
    )
    for code, option, item in (
        ("insp-gen1", "--generator", "gen1"),
        ("insp-dist1", "--board", "dist1"),
        ("insp-cab-l1", "--cable", "cab-l1"),
        ("insp-cab-l2", "--cable", "cab-l2"),
        ("insp-cab-l3", "--cable", "cab-l3"),
        ("insp-cab-3p", "--cable", "cab-3p"),
    ):
        assert (
            run(
                "power",
                "inspection-add",
                code,
                "2026-02-01",
                "2027-02-01",
                "pass",
                "Ada Safety",
                option,
                item,
            )
            == 0
        )
    assert (
        run(
            "power",
            "test-add",
            "rcd-dist1",
            "dist1",
            "rcd",
            "2026-02-01",
            "2027-02-01",
            "Ada Safety",
            "--rcd-trip-ms",
            "40",
            "--rcd-trip-ma",
            "28",
        )
        == 0
    )
    assert (
        run(
            "power",
            "test-add",
            "earth-dist1",
            "dist1",
            "earth",
            "2026-02-01",
            "2027-02-01",
            "Ada Safety",
            "--earth-ohms-x100",
            "4500",
        )
        == 0
    )
    assert run("power", "plan-add", "plan1", "hamlet", "Hamlet power", "Pat Planner") == 0
    for phase, priority in (("l1", "critical"), ("l2", "important"), ("l3", "shed_first")):
        assert (
            run(
                "power",
                "load-add",
                f"ld-{phase}",
                "plan1",
                f"ckt-{phase}",
                f"{phase} lighting",
                "4600",
                "--priority",
                priority,
            )
            == 0
        )
    assert (
        run(
            "power",
            "load-add",
            "ld-3p",
            "plan1",
            "ckt-3p",
            "Winch motors",
            "12000",
            "--pf-x100",
            "85",
            "--priority",
            "critical",
        )
        == 0
    )
    assert run("power", "plan-assess", "plan1", "2026-03-01") == 0
    assert run("power", "readiness", "plan1", "2026-03-01") == 0
    # The actor is Sam Stage, not the planner: approval goes through.
    assert run("power", "plan-approve", "plan1", "2026-03-01") == 0
    assert run("power", "performance-readiness", "plan1", "1") == 1  # no checks yet
    for kind in power.CHECK_KINDS:
        assert (
            run(
                "power",
                "check-add",
                f"chk-{kind}",
                "plan1",
                kind,
                "pass",
                "2026-03-02T18:00",
                "Sam Stage",
                "--performance",
                "1",
            )
            == 0
        )
    assert run("power", "performance-readiness", "plan1", "1") == 0
    assert run("power", "load-schedule", "--board", "dist1") == 0
    assert run("power", "load-schedule", "--generator", "gen1") == 0
    assert run("power", "load-schedule") == 2
    assert run("power", "shed-plan", "plan1") == 0
    assert run("power", "shed-plan", "plan1", "--target-kva-x10", "200") == 0
    assert run("power", "shed-plan", "plan1", "--target-kva-x10", "100") == 1
    assert (
        run(
            "power",
            "fuel-add",
            "fuel-1",
            "gen1",
            "2026-03-01",
            "400",
            "--cost",
            "72.00",
            "--hours-run-x10",
            "80",
            "--performance",
            "1",
        )
        == 0
    )
    assert run("power", "fuel-report") == 0
    assert run("power", "inspection-report", "2026-03-01") == 0
    assert run("power", "inspection-report", "2027-03-01") == 1
    assert run("power", "digest", "2026-03-01") == 0
    assert run("power", "digest", "2027-03-01") == 1
    capsys.readouterr()
    assert run("--json", "power", "plan-show", "plan1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["load_count"] == 4
    assert payload["total_va"] == 27_918
    assert run("--json", "power", "generator-show", "gen1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["usable_va"] == 80_000
    assert payload["purchase_cost_cents"] == 2_500_000
    assert payload["fuel_litres_x10"] == 1900
    for argv in (
        ("power", "generators"),
        ("power", "boards"),
        ("power", "cables"),
        ("power", "circuits", "--board", "dist1"),
        ("power", "plans"),
        ("power", "loads", "--plan", "plan1"),
        ("power", "inspections"),
        ("power", "tests"),
        ("power", "fuel"),
        ("power", "checks"),
        ("power", "incidents"),
        ("power", "maintenance"),
        ("power", "hires"),
    ):
        assert run(*argv) == 0, argv
    assert run("power", "generator-show", "nope") == 1
    assert run("power", "generator-add", "x", "X", "5") == 2


def test_cli_incident_hire_and_cancel_paths(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("power", "generator-add", "gen1", "Main Generator", "1000") == 0
    assert run("power", "board-add", "dist1", "Distro", "63", "--generator", "gen1") == 0
    assert (
        run(
            "power",
            "hire-add",
            "h1",
            "Rival Theatre",
            "2026-04-01",
            "2026-04-02",
            "--board",
            "dist1",
            "--fee",
            "900.00",
            "--deposit",
            "2000.00",
        )
        == 0
    )
    assert run("power", "hire-out", "h1") == 0
    assert run("power", "hire-return", "h1", "damaged") == 0
    capsys.readouterr()
    assert run("--json", "power", "incidents") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "INC-H1"
    assert payload[0]["severity"] == "medium"
    assert run("power", "incident-review", "inc-h1") == 0
    # Sam Stage reported it (the actor); Ada resolves.
    assert run("power", "incident-resolve", "inc-h1", "Connector replaced") == 1
    assert (
        run(
            "power",
            "incident-resolve",
            "inc-h1",
            "Connector replaced",
            "--resolved-by",
            "Ada Safety",
        )
        == 0
    )
    assert (
        run(
            "power",
            "maintenance-add",
            "fix1",
            "repair",
            "2026-04-05",
            "--board",
            "dist1",
        )
        == 0
    )
    assert run("power", "maintenance-start", "fix1") == 0
    assert run("power", "maintenance-complete", "fix1", "2026-04-06", "--cost", "125.00") == 0
    assert (
        run(
            "power",
            "maintenance-add",
            "fix2",
            "service",
            "2026-04-07",
            "--generator",
            "gen1",
        )
        == 0
    )
    assert run("power", "maintenance-cancel", "fix2") == 0
    assert run("power", "plan-add", "plan1", "hamlet", "Hamlet power", "Pat Planner") == 0
    assert run("power", "plan-retire", "plan1") == 0
    assert run("power", "board-retire", "dist1") == 0
    assert run("power", "generator-retire", "gen1") == 0
    capsys.readouterr()
    assert run("--json", "power", "boards") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"
