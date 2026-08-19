"""Flying: load model, safety gates, cascades, reports, digest."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from datetime import date
from pathlib import Path

import pytest

from cuelight import boxoffice, flying, people, portability, productions, venues
from cuelight.db import MIGRATIONS, SCHEMA_VERSION, connect, current_version
from cuelight.errors import ConflictError, NotFoundError, StateError, ValidationError
from tests.conftest import ACTOR

FLYING_TABLES = (
    "flying_systems",
    "flying_hardware",
    "flying_operators",
    "flying_plots",
    "flying_performers",
    "flying_cues",
    "flying_cue_hardware",
    "flying_signoffs",
    "flying_checks",
    "flying_flights",
    "flying_incidents",
    "flying_maintenance",
    "flying_hires",
)


def house(conn: sqlite3.Connection) -> dict[str, int]:
    """Venue, productions, people and performances; returns perf ids.

    Ada is the certified operator (to 2027), Ben a certified
    operator whose ticket runs out 2022-03-20, Mia the certified
    rigger, Pete and Gina the performers, Ivy inactive. Hamlet
    plays 2022-03-02 and 2022-03-03 evenings; Othello is a
    different production for mismatches.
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
        ("mia", "Mia Rigger"),
        ("pete", "Pete Flyer"),
        ("gina", "Gina Flyer"),
        ("sam", "Sam Stage"),
        ("ivy", "Ivy Inactive"),
    ):
        people.add_person(conn, ACTOR, code=code, name=name, email=f"{code}@example.com")
    people.set_person_status(conn, ACTOR, "IVY", "inactive")
    flying.add_operator(
        conn,
        ACTOR,
        code="op-ada",
        person_code="ADA",
        role="operator",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    flying.add_operator(
        conn,
        ACTOR,
        code="op-ben",
        person_code="BEN",
        role="operator",
        certified_on="2025-03-21",
        expires_on="2026-03-20",
    )
    flying.add_operator(
        conn,
        ACTOR,
        code="rg-mia",
        person_code="MIA",
        role="rigger",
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
    """A 20 m track, a winch, two harnesses and load-path hardware.

    Track rated 1000.0 kg at max 3.00 m/s; harness HARN1 rated
    600.0 kg with 100 of 5000 cycles used; shackle SHAK1 rated
    750.0 kg. Inspections run to 2022-12-01.
    """
    flying.add_system(
        conn,
        ACTOR,
        code="track1",
        name="Main Track",
        kind="track",
        track_length_m_x10=200,
        rated_capacity_kg_x10=10_000,
        max_speed_m_s_x100=300,
        inspection_due_on="2026-12-01",
        purchase_cost_cents=500_000,
    )
    flying.add_system(
        conn,
        ACTOR,
        code="winch1",
        name="Stage Left Winch",
        kind="motorised_winch",
        drum_diameter_mm=250,
        rated_capacity_kg_x10=8000,
        max_speed_m_s_x100=250,
        inspection_due_on="2026-12-01",
        purchase_cost_cents=350_000,
    )
    flying.add_hardware(
        conn,
        ACTOR,
        code="harn1",
        serial="H-001",
        kind="harness",
        rated_load_kg_x10=6000,
        manufactured_on="2024-01-15",
        max_age_years=10,
        max_cycles=5000,
        cycles_used=100,
        inspection_expires_on="2026-12-01",
        size_label="M",
        purchase_cost_cents=45_000,
    )
    flying.add_hardware(
        conn,
        ACTOR,
        code="harn2",
        serial="H-002",
        kind="harness",
        rated_load_kg_x10=6000,
        manufactured_on="2024-02-01",
        max_age_years=10,
        max_cycles=5000,
        cycles_used=0,
        inspection_expires_on="2026-12-01",
        size_label="S",
        purchase_cost_cents=45_000,
    )
    flying.add_hardware(
        conn,
        ACTOR,
        code="shak1",
        serial="S-001",
        kind="shackle",
        rated_load_kg_x10=7500,
        manufactured_on="2024-06-01",
        inspection_expires_on="2026-12-01",
        purchase_cost_cents=8000,
    )
    flying.add_hardware(
        conn,
        ACTOR,
        code="swiv1",
        serial="SW-001",
        kind="swivel",
        rated_load_kg_x10=9000,
        manufactured_on="2024-06-01",
        inspection_expires_on="2026-12-01",
        purchase_cost_cents=12_000,
    )


def plot(conn: sqlite3.Connection, code: str = "plot1", **overrides: object) -> dict:
    values: dict[str, object] = {
        "code": code,
        "production_code": "HAMLET",
        "title": "Ghost Flight",
        "operator_code": "ADA",
        "rigger_code": "MIA",
    }
    values.update(overrides)
    return flying.add_plot(conn, ACTOR, **values)  # type: ignore[arg-type]


def cast(conn: sqlite3.Connection, plot_code: str = "PLOT1") -> None:
    """Pete at 75.0 kg plus 5.0 kg costume on HARN1, fit passed."""
    flying.add_performer(
        conn,
        ACTOR,
        plot_code=plot_code,
        person_code="PETE",
        harness_code="HARN1",
        weight_kg_x10=750,
        costume_allowance_kg_x10=50,
        fit_checked_on="2026-02-20",
        fit_checked_by="Mia Rigger",
    )


def cues(conn: sqlite3.Connection, plot_code: str = "PLOT1") -> None:
    """One cue: 12 m at 8 m height, peak 2.00 m/s, 10 s, from 0.

    Flying mass 80.0 kg, dynamic load 96.3 kg, required rating
    481.5 kg at safety factor 5.0 against the 600.0 kg harness:
    80.25% utilised, a warning but no blocker.
    """
    flying.add_cue(
        conn,
        ACTOR,
        plot_code=plot_code,
        person_code="PETE",
        system_code="TRACK1",
        sequence=1,
        description="Ghost entrance",
        travel_m_x10=120,
        height_m_x10=80,
        peak_speed_m_s_x100=200,
        ramp_seconds_x10=10,
        duration_seconds=10,
    )
    flying.rig_cue_hardware(conn, ACTOR, plot_code=plot_code, sequence=1, hardware_code="SHAK1")


def signoffs(conn: sqlite3.Connection, plot_code: str = "PLOT1") -> None:
    """Ground, low and full passes for Pete, signed by Ada."""
    for code, stage, height in (
        ("sg-ground", "ground", 0),
        ("sg-low", "low", 15),
        ("sg-full", "full", 80),
    ):
        flying.add_signoff(
            conn,
            ACTOR,
            code=f"{code}-{plot_code.lower()}",
            plot_code=plot_code,
            person_code="PETE",
            stage=stage,
            result="pass",
            height_m_x10=height,
            signed_on="2026-02-25",
            signed_by_code="ADA",
        )


def approved(conn: sqlite3.Connection, plot_code: str = "PLOT1") -> dict:
    """A complete plot taken through assessment and approval."""
    cast(conn, plot_code)
    cues(conn, plot_code)
    signoffs(conn, plot_code)
    flying.assess_plot(conn, ACTOR, plot_code, as_of="2026-03-01")
    return flying.approve_plot(conn, ACTOR, plot_code, as_of="2026-03-01")


# --------------------------------------------------------------------- model


def test_model_arithmetic_exact() -> None:
    # Dynamic factor 1 + a/g: 2.00 m/s over 1.0 s is 1.2039.
    assert flying.dynamic_factor_bp(200, 10) == 12_039
    assert flying.dynamic_factor_bp(0, 10) == 10_000
    # 1.00 m/s over 2.0 s: a = 0.5, factor 1 + 0.5/9.81 = 1.0510.
    assert flying.dynamic_factor_bp(100, 20) == 10_510
    # 80.0 kg at 2.00 m/s over 1.0 s loads the line at 96.3 kg.
    assert flying.dynamic_load_kg_x10(800, 200, 10) == 963
    assert flying.dynamic_load_kg_x10(800, 0, 10) == 800
    # 60.0 kg at 1.00 m/s over 2.0 s: 60 * 1.05097 = 63.1 kg.
    assert flying.dynamic_load_kg_x10(600, 100, 20) == 631
    # Required rating at safety factor 5.0, allowable load back.
    assert flying.required_rating_kg_x10(963, 50) == 4815
    assert flying.required_rating_kg_x10(963, 100) == 9630
    assert flying.allowable_load_kg_x10(6000, 50) == 1200
    assert flying.allowable_load_kg_x10(4815, 50) == 963
    # Utilisation: 481.5 of 600.0 kg is 80.25%.
    assert flying.utilisation_bp(4815, 6000) == 8025
    assert flying.utilisation_bp(6000, 6000) == 10_000
    # Average speed: 12.0 m in 10 s is 1.20 m/s.
    assert flying.average_speed_m_s_x100(120, 10) == 120
    assert flying.average_speed_m_s_x100(0, 10) == 0
    # Retirement by age, including the leap-day edge.
    assert flying.retirement_date(date(2024, 1, 15), 10) == date(2034, 1, 15)
    assert flying.retirement_date(date(2024, 2, 29), 5) == date(2029, 2, 28)
    assert flying.life_used_bp(100, 5000) == 200
    assert flying.life_used_bp(5000, 5000) == 10_000
    with pytest.raises(ValidationError):
        flying.dynamic_load_kg_x10(800, 200, 0)
    with pytest.raises(ValidationError):
        flying.dynamic_load_kg_x10(-1, 200, 10)
    with pytest.raises(ValidationError):
        flying.utilisation_bp(100, 0)
    with pytest.raises(ValidationError):
        flying.average_speed_m_s_x100(120, 0)


# ------------------------------------------------------------------- systems


def test_system_registration_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    system = flying.get_system(conn, "TRACK1")
    assert system["status"] == "active"
    assert system["rated_capacity_kg_x10"] == 10_000
    assert system["allowable_at_default_factor_kg_x10"] == 2000
    assert system["cue_count"] == 0
    with pytest.raises(ConflictError) as exc:
        flying.add_system(
            conn,
            ACTOR,
            code="track1",
            name="Again",
            kind="track",
            track_length_m_x10=100,
            rated_capacity_kg_x10=5000,
            max_speed_m_s_x100=200,
            inspection_due_on="2026-12-01",
        )
    assert exc.value.code == "flying_system_exists"
    with pytest.raises(ValidationError) as exc:
        flying.add_system(
            conn,
            ACTOR,
            code="track2",
            name="No Length",
            kind="track",
            rated_capacity_kg_x10=5000,
            max_speed_m_s_x100=200,
            inspection_due_on="2026-12-01",
        )
    assert exc.value.code == "flying_track_length_required"
    with pytest.raises(ValidationError) as exc:
        flying.add_system(
            conn,
            ACTOR,
            code="drum1",
            name="No Drum",
            kind="drum",
            rated_capacity_kg_x10=5000,
            max_speed_m_s_x100=200,
            inspection_due_on="2026-12-01",
        )
    assert exc.value.code == "flying_drum_diameter_required"
    drum = flying.add_system(
        conn,
        ACTOR,
        code="drum1",
        name="Revolve Drum",
        kind="drum",
        drum_diameter_mm=400,
        rated_capacity_kg_x10=6000,
        max_speed_m_s_x100=150,
        inspection_due_on="2026-09-01",
    )
    assert drum["kind"] == "drum"
    with pytest.raises(ValidationError):
        flying.add_system(
            conn,
            ACTOR,
            code="winch2",
            name="Zero Rated",
            kind="manual_winch",
            rated_capacity_kg_x10=0,
            max_speed_m_s_x100=200,
            inspection_due_on="2026-12-01",
        )
    with pytest.raises(NotFoundError) as exc:
        flying.get_system(conn, "NOPE")
    assert exc.value.code == "flying_system_not_found"
    assert [s["code"] for s in flying.list_systems(conn, kind="track")] == ["TRACK1"]
    retired = flying.retire_system(conn, ACTOR, "WINCH1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        flying.retire_system(conn, ACTOR, "WINCH1")
    assert exc.value.code == "no_change"


def test_hardware_registration_life_and_validation(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    harness = flying.get_hardware(conn, "HARN1", as_of="2026-03-01")
    assert harness["status"] == "active"
    assert harness["retires_on"] == "2034-01-15"
    assert harness["cycles_remaining"] == 4900
    assert harness["cycle_life_bp"] == 200
    assert harness["life_state"] == "current"
    with pytest.raises(ConflictError) as exc:
        flying.add_hardware(
            conn,
            ACTOR,
            code="harn9",
            serial="H-001",
            kind="harness",
            rated_load_kg_x10=6000,
            manufactured_on="2025-01-01",
            inspection_expires_on="2026-12-01",
            size_label="L",
        )
    assert exc.value.code == "flying_serial_exists"
    with pytest.raises(ValidationError) as exc:
        flying.add_hardware(
            conn,
            ACTOR,
            code="harn9",
            serial="H-009",
            kind="harness",
            rated_load_kg_x10=6000,
            manufactured_on="2025-01-01",
            inspection_expires_on="2026-12-01",
        )
    assert exc.value.code == "flying_harness_size_required"
    with pytest.raises(ValidationError) as exc:
        flying.add_hardware(
            conn,
            ACTOR,
            code="conn1",
            serial="C-001",
            kind="connector",
            rated_load_kg_x10=6000,
            manufactured_on="2025-01-01",
            max_cycles=100,
            cycles_used=101,
            inspection_expires_on="2026-12-01",
        )
    assert exc.value.code == "flying_cycles_over_limit"
    with pytest.raises(ValidationError) as exc:
        flying.add_hardware(
            conn,
            ACTOR,
            code="conn1",
            serial="C-001",
            kind="connector",
            rated_load_kg_x10=6000,
            manufactured_on="2025-01-01",
            inspection_expires_on="2025-01-01",
        )
    assert exc.value.code == "flying_inspection_window"
    # Life states are computed on the as-of date, not asserted.
    old = flying.add_hardware(
        conn,
        ACTOR,
        code="rope1",
        serial="R-001",
        kind="wire_rope",
        rated_load_kg_x10=9000,
        manufactured_on="2016-03-01",
        max_age_years=10,
        max_cycles=100,
        cycles_used=85,
        inspection_expires_on="2026-06-01",
    )
    assert old["retires_on"] == "2026-03-01"
    assert flying.get_hardware(conn, "ROPE1", as_of="2026-02-15")["life_state"] == ("near_limit")
    aged = flying.get_hardware(conn, "ROPE1", as_of="2026-03-01")
    assert aged["age_expired"] is True
    assert aged["life_state"] == "retired_by_age"
    worn = flying.add_hardware(
        conn,
        ACTOR,
        code="carr1",
        serial="CA-001",
        kind="carrier",
        rated_load_kg_x10=5000,
        manufactured_on="2025-01-01",
        max_cycles=100,
        cycles_used=100,
        inspection_expires_on="2026-12-01",
    )
    assert worn["cycles_exhausted"] is True
    assert flying.get_hardware(conn, "CARR1", as_of="2026-03-01")["life_state"] == (
        "retired_by_cycles"
    )
    stale = flying.get_hardware(conn, "SHAK1", as_of="2026-12-02")
    assert stale["inspection_expired"] is True
    assert stale["life_state"] == "inspection_expired"
    assert [h["code"] for h in flying.list_hardware(conn, kind="harness")] == [
        "HARN1",
        "HARN2",
    ]


def test_asset_retire_refused_while_out_or_in_work(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    flying.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="hardware",
        asset_code="SWIV1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-02",
    )
    flying.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        flying.retire_hardware(conn, ACTOR, "SWIV1")
    assert exc.value.code == "flying_asset_on_hire"
    flying.hire_return(conn, ACTOR, "H1", condition_in="good")
    flying.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="system",
        asset_code="WINCH1",
        kind="repair",
        scheduled_on="2026-04-05",
    )
    flying.start_maintenance(conn, ACTOR, "FIX1")
    with pytest.raises(StateError) as exc:
        flying.retire_system(conn, ACTOR, "WINCH1")
    assert exc.value.code == "flying_asset_in_maintenance"


# ----------------------------------------------------------------- operators


def test_operator_certification_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    operator = flying.get_operator(conn, "OP-ADA")
    assert operator["person_code"] == "ADA"
    assert operator["role"] == "operator"
    with pytest.raises(ConflictError) as exc:
        flying.add_operator(
            conn,
            ACTOR,
            code="op-ada2",
            person_code="ADA",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "flying_operator_exists"
    # The same person may hold the other role as a separate record.
    both = flying.add_operator(
        conn,
        ACTOR,
        code="rg-ada",
        person_code="ADA",
        role="rigger",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    assert both["role"] == "rigger"
    with pytest.raises(ValidationError) as exc:
        flying.add_operator(
            conn,
            ACTOR,
            code="op-sam",
            person_code="SAM",
            role="operator",
            certified_on="2026-06-01",
            expires_on="2026-06-01",
        )
    assert exc.value.code == "certification_window"
    with pytest.raises(StateError) as exc:
        flying.add_operator(
            conn,
            ACTOR,
            code="op-ivy",
            person_code="IVY",
            role="operator",
            certified_on="2026-01-01",
            expires_on="2027-01-01",
        )
    assert exc.value.code == "person_inactive"
    suspended = flying.suspend_operator(conn, ACTOR, "OP-BEN")
    assert suspended["status"] == "suspended"
    with pytest.raises(StateError) as exc:
        flying.suspend_operator(conn, ACTOR, "OP-BEN")
    assert exc.value.code == "no_change"
    revived = flying.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-01")
    assert revived["status"] == "active"
    # Past the window, reactivation marks the record expired instead.
    flying.suspend_operator(conn, ACTOR, "OP-BEN")
    with pytest.raises(StateError) as exc:
        flying.reactivate_operator(conn, ACTOR, "OP-BEN", as_of="2026-03-21")
    assert exc.value.code == "flying_operator_expired"
    assert flying.get_operator(conn, "OP-BEN")["status"] == "expired"
    with pytest.raises(StateError) as exc:
        flying.suspend_operator(conn, ACTOR, "OP-BEN")
    assert exc.value.code == "flying_operator_expired"
    assert [o["code"] for o in flying.list_operators(conn, role="rigger")] == [
        "RG-ADA",
        "RG-MIA",
    ]


# --------------------------------------------------------------------- plots


def test_plot_assessment_prerequisites(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    bare = plot(conn, operator_code=None, rigger_code=None)
    assert bare["status"] == "draft"
    with pytest.raises(StateError) as exc:
        flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "flying_plot_not_assessable"
    assert "no certified operator" in str(exc.value)
    assert "no certified rigger" in str(exc.value)
    # Crew must hold the certification for the role they fill.
    with pytest.raises(StateError) as exc:
        flying.set_plot_crew(conn, ACTOR, "PLOT1", "operator", "SAM", as_of="2026-03-01")
    assert exc.value.code == "operator_uncertified"
    with pytest.raises(StateError) as exc:
        flying.set_plot_crew(conn, ACTOR, "PLOT1", "rigger", "ADA", as_of="2026-03-01")
    assert exc.value.code == "rigger_uncertified"
    flying.set_plot_crew(conn, ACTOR, "PLOT1", "operator", "ADA", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        flying.set_plot_crew(conn, ACTOR, "PLOT1", "operator", "ADA", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    flying.set_plot_crew(conn, ACTOR, "PLOT1", "rigger", "MIA", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert "no performers" in str(exc.value)
    cast(conn)
    with pytest.raises(StateError) as exc:
        flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert "no cues" in str(exc.value)
    cues(conn)
    assessed = flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert assessed["status"] == "risk_assessed"
    with pytest.raises(StateError) as exc:
        flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # One person cannot crew both roles, at creation or by swap.
    with pytest.raises(ValidationError) as exc:
        plot(conn, "plot2", operator_code="ADA", rigger_code="ADA")
    assert exc.value.code == "flying_operator_is_rigger"
    flying.add_operator(
        conn,
        ACTOR,
        code="rg-ada",
        person_code="ADA",
        role="rigger",
        certified_on="2026-01-01",
        expires_on="2027-01-01",
    )
    with pytest.raises(StateError) as exc:
        flying.set_plot_crew(conn, ACTOR, "PLOT1", "rigger", "ADA", as_of="2026-03-01")
    assert exc.value.code == "flying_operator_is_rigger"
    # A suspended operator blocks assessment on the day.
    plot(conn, "plot3", operator_code="BEN")
    cast(conn, "PLOT3")
    cues(conn, "PLOT3")
    flying.suspend_operator(conn, ACTOR, "OP-BEN")
    with pytest.raises(StateError) as exc:
        flying.assess_plot(conn, ACTOR, "PLOT3", as_of="2026-03-01")
    assert "suspended" in str(exc.value)


def test_plot_on_frozen_production_refused(conn: sqlite3.Connection) -> None:
    house(conn)
    productions.set_production_status(conn, ACTOR, "OTHELLO", "cancelled")
    with pytest.raises(StateError) as exc:
        plot(conn, production_code="OTHELLO")
    assert exc.value.code == "production_frozen"


def test_approval_gate_and_separation_of_duties(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert gate["ready"] is True
    assert gate["blockers"] == []
    # 80.25% utilisation warns but never blocks.
    assert [w["code"] for w in gate["warnings"]] == ["load_near_weakest_rating"]
    assert gate["peak_dynamic_load_kg_x10"] == 963
    assert gate["peak_utilisation_bp"] == 8025
    assert gate["cues"][0]["weakest_link"] == "harness HARN1"
    # The operator cannot sign off their own plot.
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, "Ada Operator", "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "approver_is_operator"
    approved_plot = flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert approved_plot["status"] == "approved"
    assert approved_plot["approved_by"] == ACTOR
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "no_change"
    # An approved plot is frozen against every structural change.
    with pytest.raises(StateError) as exc:
        flying.add_cue(
            conn,
            ACTOR,
            plot_code="PLOT1",
            person_code="PETE",
            system_code="WINCH1",
            sequence=2,
            description="Late idea",
            travel_m_x10=0,
            height_m_x10=50,
            peak_speed_m_s_x100=100,
            duration_seconds=10,
            start_offset_seconds=60,
        )
    assert exc.value.code == "flying_plot_approved"
    with pytest.raises(StateError) as exc:
        flying.set_plot_crew(conn, ACTOR, "PLOT1", "operator", "BEN", as_of="2026-03-01")
    assert exc.value.code == "flying_plot_approved"
    with pytest.raises(StateError) as exc:
        flying.rig_cue_hardware(conn, ACTOR, plot_code="PLOT1", sequence=1, hardware_code="SWIV1")
    assert exc.value.code == "flying_plot_approved"
    retired = flying.retire_plot(conn, ACTOR, "PLOT1")
    assert retired["status"] == "retired"
    with pytest.raises(StateError) as exc:
        flying.retire_plot(conn, ACTOR, "PLOT1")
    assert exc.value.code == "no_change"
    with pytest.raises(StateError) as exc:
        flying.add_performer(
            conn,
            ACTOR,
            plot_code="PLOT1",
            person_code="GINA",
            harness_code="HARN2",
            weight_kg_x10=600,
            fit_checked_on="2026-02-20",
            fit_checked_by="Mia Rigger",
        )
    assert exc.value.code == "flying_plot_retired"


def test_approval_refused_from_draft_and_with_blockers(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "flying_plot_not_assessed"
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    # No sign-offs yet: the gate refuses approval.
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "flying_plot_not_ready"
    assert "full-height sign-off" in str(exc.value)
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert [b["code"] for b in gate["blockers"]] == ["signoff_incomplete"]
    assert gate["performers"][0]["progression"] == "none"


# --------------------------------------------------------------- performers


def test_performer_rules_and_fit_checks(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    with pytest.raises(ValidationError) as exc:
        flying.add_performer(
            conn,
            ACTOR,
            plot_code="PLOT1",
            person_code="PETE",
            harness_code="SHAK1",
            weight_kg_x10=750,
            fit_checked_on="2026-02-20",
            fit_checked_by="Mia Rigger",
        )
    assert exc.value.code == "flying_not_a_harness"
    cast(conn)
    performer = flying.list_performers(conn, plot_code="PLOT1")[0]
    assert performer["flying_mass_kg_x10"] == 800
    assert performer["fit_expires_on"] == "2026-05-21"
    with pytest.raises(ConflictError) as exc:
        cast(conn)
    assert exc.value.code == "flying_performer_exists"
    with pytest.raises(ConflictError) as exc:
        flying.add_performer(
            conn,
            ACTOR,
            plot_code="PLOT1",
            person_code="GINA",
            harness_code="HARN1",
            weight_kg_x10=600,
            fit_checked_on="2026-02-20",
            fit_checked_by="Mia Rigger",
        )
    assert exc.value.code == "flying_harness_shared"
    # A failed fit is recorded and blocks; a passing recheck clears.
    gina = flying.add_performer(
        conn,
        ACTOR,
        plot_code="PLOT1",
        person_code="GINA",
        harness_code="HARN2",
        weight_kg_x10=600,
        fit_checked_on="2026-02-20",
        fit_result="fail",
        fit_checked_by="Mia Rigger",
    )
    assert gina["fit_result"] == "fail"
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert "fit_check_failed" in [b["code"] for b in gate["blockers"]]
    with pytest.raises(ValidationError) as exc:
        flying.record_fit_check(
            conn,
            ACTOR,
            "PLOT1",
            "GINA",
            fit_checked_on="2026-02-19",
            fit_result="pass",
            fit_checked_by="Mia Rigger",
        )
    assert exc.value.code == "flying_fit_check_backdated"
    rechecked = flying.record_fit_check(
        conn,
        ACTOR,
        "PLOT1",
        "GINA",
        weight_kg_x10=610,
        fit_checked_on="2026-02-27",
        fit_result="pass",
        fit_checked_by="Mia Rigger",
    )
    assert rechecked["flying_mass_kg_x10"] == 610
    assert flying.readiness(conn, "PLOT1", as_of="2026-03-01")["ready"] is True
    # Ninety days on, the fit check is stale and blocks again.
    stale = flying.readiness(conn, "PLOT1", as_of="2026-05-22")
    assert "fit_check_stale" in [b["code"] for b in stale["blockers"]]
    # Withdrawal: Gina flies no cues and may go; Pete may not.
    withdrawn = flying.withdraw_performer(conn, ACTOR, "PLOT1", "GINA")
    assert withdrawn["status"] == "withdrawn"
    with pytest.raises(StateError) as exc:
        flying.withdraw_performer(conn, ACTOR, "PLOT1", "PETE")
    assert exc.value.code == "flying_performer_cued"
    with pytest.raises(NotFoundError) as exc:
        flying.withdraw_performer(conn, ACTOR, "PLOT1", "SAM")
    assert exc.value.code == "flying_performer_not_found"


def test_failed_fit_check_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    assert flying.get_plot(conn, "PLOT1")["status"] == "approved"
    flying.record_fit_check(
        conn,
        ACTOR,
        "PLOT1",
        "PETE",
        fit_checked_on="2026-03-05",
        fit_result="fail",
        fit_checked_by="Mia Rigger",
    )
    dropped = flying.get_plot(conn, "PLOT1")
    assert dropped["status"] == "risk_assessed"
    assert dropped["approved_by"] == ""


# --------------------------------------------------------------------- cues


def test_cue_rules(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    cue = flying.list_cues(conn, plot_code="PLOT1")[0]
    assert cue["dynamic_load_kg_x10"] == 963
    assert cue["required_rating_kg_x10"] == 4815
    assert cue["weakest_link"] == "harness HARN1"
    assert cue["allowable_load_kg_x10"] == 1200
    assert cue["load_ok"] is True
    assert cue["average_speed_m_s_x100"] == 120
    base: dict[str, object] = {
        "plot_code": "PLOT1",
        "person_code": "PETE",
        "system_code": "WINCH1",
        "sequence": 2,
        "description": "Second flight",
        "travel_m_x10": 0,
        "height_m_x10": 60,
        "peak_speed_m_s_x100": 150,
        "duration_seconds": 10,
        "start_offset_seconds": 60,
    }

    def add(**overrides: object) -> dict:
        values = dict(base)
        values.update(overrides)
        return flying.add_cue(conn, ACTOR, **values)  # type: ignore[arg-type]

    with pytest.raises(ConflictError) as exc:
        add(sequence=1)
    assert exc.value.code == "flying_cue_sequence_exists"
    with pytest.raises(ValidationError) as exc:
        add(height_m_x10=151)
    assert exc.value.code == "flying_cue_over_ceiling"
    with pytest.raises(ValidationError) as exc:
        add(peak_speed_m_s_x100=251)
    assert exc.value.code == "flying_cue_over_system_speed"
    with pytest.raises(ValidationError) as exc:
        add(system_code="TRACK1", travel_m_x10=201, duration_seconds=20)
    assert exc.value.code == "flying_cue_over_track"
    with pytest.raises(ValidationError) as exc:
        # 12 m in 5 s averages 2.40 m/s, over the 1.50 peak.
        add(travel_m_x10=120, duration_seconds=5)
    assert exc.value.code == "flying_cue_speed_impossible"
    with pytest.raises(ConflictError) as exc:
        add(start_offset_seconds=0, system_code="TRACK1", duration_seconds=5)
    # Offset 0 does not go backwards, but Pete and the track are busy.
    assert exc.value.code in (
        "flying_cue_performer_overlap",
        "flying_cue_system_overlap",
    )
    with pytest.raises(ConflictError) as exc:
        add(start_offset_seconds=5)
    assert exc.value.code == "flying_cue_performer_overlap"
    flying.add_performer(
        conn,
        ACTOR,
        plot_code="PLOT1",
        person_code="GINA",
        harness_code="HARN2",
        weight_kg_x10=600,
        fit_checked_on="2026-02-20",
        fit_checked_by="Mia Rigger",
    )
    with pytest.raises(ConflictError) as exc:
        add(person_code="GINA", system_code="TRACK1", start_offset_seconds=5)
    assert exc.value.code == "flying_cue_system_overlap"
    second = add()
    assert second["sequence"] == 2
    with pytest.raises(ValidationError) as exc:
        add(sequence=3, start_offset_seconds=30)
    assert exc.value.code == "flying_cue_offset_backwards"
    with pytest.raises(NotFoundError) as exc:
        add(sequence=3, person_code="SAM", start_offset_seconds=120)
    assert exc.value.code == "flying_performer_not_found"
    # Rigging: duplicates and the performer's own harness refuse.
    with pytest.raises(ConflictError) as exc:
        flying.rig_cue_hardware(conn, ACTOR, plot_code="PLOT1", sequence=1, hardware_code="SHAK1")
    assert exc.value.code == "flying_hardware_already_rigged"
    with pytest.raises(ConflictError) as exc:
        flying.rig_cue_hardware(conn, ACTOR, plot_code="PLOT1", sequence=1, hardware_code="HARN1")
    assert exc.value.code == "flying_hardware_already_rigged"
    with pytest.raises(NotFoundError) as exc:
        flying.rig_cue_hardware(conn, ACTOR, plot_code="PLOT1", sequence=9, hardware_code="SWIV1")
    assert exc.value.code == "flying_cue_not_found"
    rigged = flying.rig_cue_hardware(
        conn, ACTOR, plot_code="PLOT1", sequence=2, hardware_code="SWIV1", role="backup"
    )
    assert rigged["load_path"][0]["role"] == "backup"


def test_load_gate_weakest_link(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # A 400.0 kg connector in the path is the weakest link and the
    # 481.5 kg requirement overloads it.
    flying.add_hardware(
        conn,
        ACTOR,
        code="conn1",
        serial="C-001",
        kind="connector",
        rated_load_kg_x10=4000,
        manufactured_on="2025-01-01",
        inspection_expires_on="2026-12-01",
    )
    plot(conn)
    cast(conn)
    cues(conn)
    flying.rig_cue_hardware(conn, ACTOR, plot_code="PLOT1", sequence=1, hardware_code="CONN1")
    cue = flying.list_cues(conn, plot_code="PLOT1")[0]
    assert cue["weakest_link"] == "connector CONN1"
    assert cue["load_ok"] is False
    assert cue["utilisation_bp"] == 12_038
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert [b["code"] for b in gate["blockers"]] == ["load_over_weakest_rating"]
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    assert exc.value.code == "flying_plot_not_ready"
    report = flying.cue_load_report(conn, plot_code="PLOT1")
    assert report["overloaded_count"] == 1
    assert report["peak_utilisation_bp"] == 12_038
    # A heavier performer on the same cue overloads the harness too.
    plot(conn, "plot2")
    flying.add_performer(
        conn,
        ACTOR,
        plot_code="PLOT2",
        person_code="GINA",
        harness_code="HARN2",
        weight_kg_x10=1100,
        costume_allowance_kg_x10=100,
        fit_checked_on="2026-02-20",
        fit_checked_by="Mia Rigger",
    )
    heavy = flying.add_cue(
        conn,
        ACTOR,
        plot_code="PLOT2",
        person_code="GINA",
        system_code="TRACK1",
        sequence=1,
        description="Heavy flight",
        travel_m_x10=60,
        height_m_x10=60,
        peak_speed_m_s_x100=200,
        duration_seconds=10,
    )
    # 120.0 kg flying mass loads at 144.5 kg; x5 needs 722.5 kg.
    assert heavy["dynamic_load_kg_x10"] == 1445
    assert heavy["required_rating_kg_x10"] == 7225
    assert heavy["load_ok"] is False


def test_cue_sequence_gap_blocks_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    flying.add_cue(
        conn,
        ACTOR,
        plot_code="PLOT1",
        person_code="PETE",
        system_code="TRACK1",
        sequence=2,
        description="Only cue, numbered two",
        travel_m_x10=60,
        height_m_x10=60,
        peak_speed_m_s_x100=150,
        duration_seconds=10,
    )
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert "cue_sequence_gap" in [b["code"] for b in gate["blockers"]]


# ----------------------------------------------------------------- sign-offs


def test_signoff_progression_gates(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)

    def sign(code: str, stage: str, height: int, **overrides: object) -> dict:
        values: dict[str, object] = {
            "code": code,
            "plot_code": "PLOT1",
            "person_code": "PETE",
            "stage": stage,
            "result": "pass",
            "height_m_x10": height,
            "signed_on": "2026-02-25",
            "signed_by_code": "ADA",
        }
        values.update(overrides)
        return flying.add_signoff(conn, ACTOR, **values)  # type: ignore[arg-type]

    # Stages are earned in order.
    with pytest.raises(StateError) as exc:
        sign("sg-low", "low", 15)
    assert exc.value.code == "flying_signoff_progression"
    with pytest.raises(StateError) as exc:
        sign("sg-full", "full", 80)
    assert exc.value.code == "flying_signoff_progression"
    # Heights belong to their stage.
    with pytest.raises(ValidationError) as exc:
        sign("sg-ground", "ground", 10)
    assert exc.value.code == "flying_signoff_height"
    sign("sg-ground", "ground", 0)
    with pytest.raises(ValidationError) as exc:
        sign("sg-low", "low", 21)
    assert exc.value.code == "flying_signoff_height"
    with pytest.raises(ValidationError) as exc:
        sign("sg-full", "full", 20)
    assert exc.value.code == "flying_signoff_height"
    # The signer is certified and is not the performer.
    with pytest.raises(StateError) as exc:
        sign("sg-low", "low", 15, signed_by_code="PETE")
    assert exc.value.code == "flying_signoff_self"
    with pytest.raises(StateError) as exc:
        sign("sg-low", "low", 15, signed_by_code="SAM")
    assert exc.value.code == "flying_signer_uncertified"
    # Ben's ticket is current on 2022-02-25 but not on 2022-03-21.
    sign("sg-low", "low", 15, signed_by_code="BEN")
    with pytest.raises(StateError) as exc:
        sign("sg-full", "full", 80, signed_on="2026-03-21", signed_by_code="BEN")
    assert exc.value.code == "flying_signer_uncertified"
    # A rigger may sign too.
    sign("sg-full", "full", 80, signed_by_code="MIA")
    performer = flying.list_performers(conn, plot_code="PLOT1")[0]
    assert performer["progression"] == "full"
    assert [s["code"] for s in flying.list_signoffs(conn, plot_code="PLOT1")] == [
        "SG-GROUND",
        "SG-LOW",
        "SG-FULL",
    ]
    # A later failure revokes the stage until a later pass.
    sign("sg-full-2", "full", 80, result="fail", signed_on="2026-02-26")
    performer = flying.list_performers(conn, plot_code="PLOT1")[0]
    assert performer["progression"] == "low"
    sign("sg-full-3", "full", 80, signed_on="2026-02-27")
    assert flying.list_performers(conn, plot_code="PLOT1")[0]["progression"] == "full"


def test_failed_signoff_drops_approval(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    flying.add_signoff(
        conn,
        ACTOR,
        code="sg-recheck",
        plot_code="PLOT1",
        person_code="PETE",
        stage="full",
        result="fail",
        height_m_x10=80,
        signed_on="2026-03-05",
        signed_by_code="ADA",
    )
    assert flying.get_plot(conn, "PLOT1")["status"] == "risk_assessed"
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-06")
    assert "signoff_incomplete" in [b["code"] for b in gate["blockers"]]


# -------------------------------------------------------------------- checks


def test_performance_readiness_checks(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    gate = flying.performance_readiness(conn, "PLOT1", perfs["evening"])
    assert gate["ready"] is False
    assert gate["blocker_count"] == len(flying.CHECK_KINDS)
    assert {b["code"] for b in gate["blockers"]} == {"check_missing"}
    for kind in flying.CHECK_KINDS:
        flying.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plot_code="PLOT1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Mia Rigger",
            performance_id=perfs["evening"],
        )
    gate = flying.performance_readiness(conn, "PLOT1", perfs["evening"])
    assert gate["ready"] is True
    assert gate["peak_dynamic_load_kg_x10"] == 963
    with pytest.raises(ValidationError) as exc:
        flying.performance_readiness(conn, "PLOT1", perfs["other"])
    assert exc.value.code == "performance_plot_mismatch"
    with pytest.raises(ValidationError) as exc:
        flying.add_check(
            conn,
            ACTOR,
            code="chk-wrong",
            plot_code="PLOT1",
            kind="comms",
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Mia Rigger",
            performance_id=perfs["other"],
        )
    assert exc.value.code == "performance_plot_mismatch"
    # Checks for the next performance are a separate set.
    gate = flying.performance_readiness(conn, "PLOT1", perfs["next"])
    assert gate["ready"] is False


def test_failing_check_drops_approval_and_latest_governs(
    conn: sqlite3.Connection,
) -> None:
    perfs = house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    for kind in flying.CHECK_KINDS:
        flying.add_check(
            conn,
            ACTOR,
            code=f"chk-{kind}",
            plot_code="PLOT1",
            kind=kind,
            result="pass",
            checked_at="2026-03-02T18:00",
            checked_by="Mia Rigger",
            performance_id=perfs["evening"],
        )
    failed = flying.add_check(
        conn,
        ACTOR,
        code="chk-estop-2",
        plot_code="PLOT1",
        kind="e_stop",
        result="fail",
        checked_at="2026-03-02T18:30",
        checked_by="Mia Rigger",
        performance_id=perfs["evening"],
    )
    assert failed["plots_unapproved"] == ["PLOT1"]
    assert flying.get_plot(conn, "PLOT1")["status"] == "risk_assessed"
    gate = flying.performance_readiness(conn, "PLOT1", perfs["evening"])
    codes = [b["code"] for b in gate["blockers"]]
    assert "plot_not_approved" in codes
    assert "check_failing" in codes
    # A later pass governs the check; approval is re-earned.
    flying.add_check(
        conn,
        ACTOR,
        code="chk-estop-3",
        plot_code="PLOT1",
        kind="e_stop",
        result="pass",
        checked_at="2026-03-02T18:45",
        checked_by="Mia Rigger",
        performance_id=perfs["evening"],
    )
    flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-02")
    assert flying.performance_readiness(conn, "PLOT1", perfs["evening"])["ready"] is True
    assert len(flying.list_checks(conn, plot_code="PLOT1", kind="e_stop")) == 3


# ------------------------------------------------------------------- flights


def test_flights_cycles_fees_and_report(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        flying.record_flights(
            conn,
            ACTOR,
            code="fl1",
            plot_code="PLOT1",
            performance_id=perfs["evening"],
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "flying_plot_not_approved"
    flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    with pytest.raises(ValidationError) as exc:
        flying.record_flights(
            conn,
            ACTOR,
            code="fl1",
            plot_code="PLOT1",
            performance_id=perfs["other"],
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "performance_plot_mismatch"
    flown = flying.record_flights(
        conn,
        ACTOR,
        code="fl1",
        plot_code="PLOT1",
        performance_id=perfs["evening"],
        flights_count=2,
        operator_fee_cents=25_000,
        recorded_on="2026-03-02",
    )
    # One cue flown twice: harness and shackle each gain 2 cycles.
    assert flown["cycles_added"] == {"HARN1": 2, "SHAK1": 2}
    assert flying.get_hardware(conn, "HARN1", as_of="2026-03-02")["cycles_used"] == 102
    assert flying.get_hardware(conn, "SHAK1", as_of="2026-03-02")["cycles_used"] == 2
    with pytest.raises(ConflictError) as exc:
        flying.record_flights(
            conn,
            ACTOR,
            code="fl2",
            plot_code="PLOT1",
            performance_id=perfs["evening"],
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "flying_flight_exists"
    flying.record_flights(
        conn,
        ACTOR,
        code="fl2",
        plot_code="PLOT1",
        performance_id=perfs["next"],
        flights_count=1,
        operator_fee_cents=12_500,
        recorded_on="2026-03-03",
    )
    report = flying.flight_report(conn, production_code="HAMLET")
    assert report["total_flights"] == 3
    assert report["performance_count"] == 2
    assert report["total_operator_fee_cents"] == 37_500
    assert report["plots"][0]["code"] == "PLOT1"
    assert flying.get_plot(conn, "PLOT1")["flight_fee_cents"] == 37_500
    assert len(flying.list_flights(conn, plot_code="PLOT1")) == 2


def test_flights_refused_past_cycle_limit(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    # A harness with one cycle of life left.
    flying.add_hardware(
        conn,
        ACTOR,
        code="harn9",
        serial="H-009",
        kind="harness",
        rated_load_kg_x10=6000,
        manufactured_on="2025-01-01",
        max_cycles=101,
        cycles_used=100,
        inspection_expires_on="2026-12-01",
        size_label="M",
    )
    plot(conn)
    flying.add_performer(
        conn,
        ACTOR,
        plot_code="PLOT1",
        person_code="PETE",
        harness_code="HARN9",
        weight_kg_x10=750,
        costume_allowance_kg_x10=50,
        fit_checked_on="2026-02-20",
        fit_checked_by="Mia Rigger",
    )
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    with pytest.raises(StateError) as exc:
        flying.record_flights(
            conn,
            ACTOR,
            code="fl1",
            plot_code="PLOT1",
            performance_id=perfs["evening"],
            flights_count=2,
            recorded_on="2026-03-02",
        )
    assert exc.value.code == "flying_cycles_exhausted"
    # Refused whole: no cycles were added anywhere.
    assert flying.get_hardware(conn, "HARN9", as_of="2026-03-02")["cycles_used"] == 100
    assert flying.get_hardware(conn, "SHAK1", as_of="2026-03-02")["cycles_used"] == 0
    flying.record_flights(
        conn,
        ACTOR,
        code="fl1",
        plot_code="PLOT1",
        performance_id=perfs["evening"],
        flights_count=1,
        recorded_on="2026-03-02",
    )
    assert flying.get_hardware(conn, "HARN9", as_of="2026-03-02")["cycles_used"] == 101
    # At the limit the harness blocks the gate from then on.
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-03")
    assert "hardware_retired_by_cycles" in [b["code"] for b in gate["blockers"]]


# ----------------------------------------------------------------- incidents


def test_incident_quarantine_drop_and_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    incident = flying.add_incident(
        conn,
        ACTOR,
        code="inc1",
        asset_kind="hardware",
        asset_code="SHAK1",
        reported_by="Mia Rigger",
        severity="high",
        description="Shackle pin bent after the ghost entrance",
    )
    assert incident["quarantined"] is True
    assert incident["plots_unapproved"] == ["PLOT1"]
    assert flying.get_hardware(conn, "SHAK1", as_of="2026-03-02")["status"] == "quarantined"
    assert flying.get_plot(conn, "PLOT1")["status"] == "risk_assessed"
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-02")
    codes = [b["code"] for b in gate["blockers"]]
    assert "hardware_not_active" in codes
    assert "open_incidents" in codes
    # Release is refused while the incident is open.
    with pytest.raises(StateError) as exc:
        flying.release_hardware(conn, ACTOR, "SHAK1", as_of="2026-03-02")
    assert exc.value.code == "flying_hardware_open_incidents"
    reviewed = flying.review_incident(conn, ACTOR, "INC1")
    assert reviewed["status"] == "under_review"
    with pytest.raises(StateError) as exc:
        flying.resolve_incident(
            conn, ACTOR, "INC1", resolution="Pin replaced", resolved_by="Mia Rigger"
        )
    assert exc.value.code == "resolver_is_reporter"
    resolved = flying.resolve_incident(
        conn, ACTOR, "INC1", resolution="Pin replaced and proof loaded"
    )
    assert resolved["status"] == "resolved"
    assert resolved["resolved_by"] == ACTOR
    # Resolution alone does not release the quarantine.
    assert flying.get_hardware(conn, "SHAK1", as_of="2026-03-02")["status"] == "quarantined"
    released = flying.release_hardware(conn, ACTOR, "SHAK1", as_of="2026-03-02")
    assert released["status"] == "active"
    with pytest.raises(StateError) as exc:
        flying.release_hardware(conn, ACTOR, "SHAK1", as_of="2026-03-02")
    assert exc.value.code == "flying_hardware_not_quarantined"
    flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-02")
    assert flying.get_plot(conn, "PLOT1")["status"] == "approved"
    assert len(flying.list_incidents(conn, asset_kind="hardware", asset_code="SHAK1")) == 1


def test_incident_targets_and_system_drop(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    with pytest.raises(ValidationError) as exc:
        flying.add_incident(conn, ACTOR, code="inc0", severity="low", description="Nowhere")
    assert exc.value.code == "flying_incident_target_required"
    with pytest.raises(ValidationError) as exc:
        flying.add_incident(
            conn,
            ACTOR,
            code="inc0",
            asset_code="TRACK1",
            severity="low",
            description="Half a target",
        )
    assert exc.value.code == "flying_incident_target_required"
    # A low-severity incident on the system still drops approval:
    # approval never survives contrary evidence.
    incident = flying.add_incident(
        conn,
        ACTOR,
        code="inc1",
        plot_code="PLOT1",
        asset_kind="system",
        asset_code="TRACK1",
        severity="low",
        description="Track squeaks at the crossover",
    )
    assert incident["quarantined"] is False
    assert incident["plots_unapproved"] == ["PLOT1"]
    assert flying.get_system(conn, "TRACK1")["status"] == "active"
    with pytest.raises(StateError) as exc:
        flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-02")
    assert exc.value.code == "flying_plot_not_ready"
    flying.resolve_incident(
        conn, ACTOR, "INC1", resolution="Track lubricated", resolved_by="Ada Operator"
    )
    flying.approve_plot(conn, ACTOR, "PLOT1", as_of="2026-03-02")
    assert flying.get_plot(conn, "PLOT1")["status"] == "approved"


# --------------------------------------------------------------- maintenance


def test_maintenance_down_release_and_inspection(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    flying.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="system",
        asset_code="TRACK1",
        kind="track_service",
        scheduled_on="2026-04-05",
        technician="Rigging Co",
    )
    started = flying.start_maintenance(conn, ACTOR, "FIX1")
    assert started["asset_downed"] is True
    assert started["plots_unapproved"] == ["PLOT1"]
    assert flying.get_system(conn, "TRACK1")["status"] == "maintenance"
    with pytest.raises(StateError) as exc:
        flying.start_maintenance(conn, ACTOR, "FIX1")
    assert exc.value.code == "flying_maintenance_not_scheduled"
    with pytest.raises(ValidationError) as exc:
        flying.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-04-04", cost_cents=100)
    assert exc.value.code == "flying_maintenance_backdated"
    with pytest.raises(ValidationError) as exc:
        flying.complete_maintenance(
            conn,
            ACTOR,
            "FIX1",
            completed_on="2026-04-06",
            cost_cents=100,
            next_inspection_on="2027-04-06",
        )
    assert exc.value.code == "flying_next_inspection_kind"
    done = flying.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-04-06", cost_cents=12_500
    )
    assert done["asset_released"] is True
    assert flying.get_system(conn, "TRACK1")["status"] == "active"
    assert flying.get_system(conn, "TRACK1")["maintenance_cost_cents"] == 12_500
    # An inspection states the next due date.
    flying.add_maintenance(
        conn,
        ACTOR,
        code="insp1",
        asset_kind="hardware",
        asset_code="HARN1",
        kind="inspection",
        scheduled_on="2026-11-20",
    )
    started = flying.start_maintenance(conn, ACTOR, "INSP1")
    assert started["asset_downed"] is False  # inspections do not down
    flying.complete_maintenance(
        conn,
        ACTOR,
        "INSP1",
        completed_on="2026-11-21",
        cost_cents=7500,
        next_inspection_on="2027-11-21",
    )
    harness = flying.get_hardware(conn, "HARN1", as_of="2026-11-22")
    assert harness["inspection_expires_on"] == "2027-11-21"
    assert harness["maintenance_by_kind_cents"]["inspection"] == 7500
    with pytest.raises(StateError) as exc:
        flying.cancel_maintenance(conn, ACTOR, "INSP1")
    assert exc.value.code == "flying_maintenance_closed"
    assert len(flying.list_maintenance(conn, status="done")) == 2


def test_maintenance_never_clears_quarantine(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    flying.add_incident(
        conn,
        ACTOR,
        code="inc1",
        asset_kind="hardware",
        asset_code="HARN1",
        severity="medium",
        description="Webbing nicked on a flat edge",
    )
    assert flying.get_hardware(conn, "HARN1", as_of="2026-03-01")["status"] == "quarantined"
    flying.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="hardware",
        asset_code="HARN1",
        kind="harness_service",
        scheduled_on="2026-03-05",
    )
    started = flying.start_maintenance(conn, ACTOR, "FIX1")
    assert started["asset_downed"] is False  # already quarantined
    done = flying.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-03-06", cost_cents=5000
    )
    assert done["asset_released"] is False
    assert flying.get_hardware(conn, "HARN1", as_of="2026-03-06")["status"] == "quarantined"
    flying.resolve_incident(
        conn, ACTOR, "INC1", resolution="Webbing replaced", resolved_by="Ada Operator"
    )
    released = flying.release_hardware(conn, ACTOR, "HARN1", as_of="2026-03-06")
    assert released["status"] == "active"


def test_maintenance_overlap_and_cancel_release(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    for code in ("fix1", "fix2"):
        flying.add_maintenance(
            conn,
            ACTOR,
            code=code,
            asset_kind="system",
            asset_code="WINCH1",
            kind="repair",
            scheduled_on="2026-04-05",
        )
        flying.start_maintenance(conn, ACTOR, code)
    assert flying.get_system(conn, "WINCH1")["status"] == "maintenance"
    done = flying.complete_maintenance(
        conn, ACTOR, "FIX1", completed_on="2026-04-06", cost_cents=1000
    )
    assert done["asset_released"] is False  # second job still running
    assert flying.get_system(conn, "WINCH1")["status"] == "maintenance"
    cancelled = flying.cancel_maintenance(conn, ACTOR, "FIX2")
    assert cancelled["asset_released"] is True
    assert flying.get_system(conn, "WINCH1")["status"] == "active"
    # Cancelled work never counts as spend.
    assert flying.get_system(conn, "WINCH1")["maintenance_cost_cents"] == 1000


# --------------------------------------------------------------------- hires


def test_hire_overlap_and_lifecycle(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    hire = flying.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="system",
        asset_code="WINCH1",
        hirer="Rival Theatre",
        starts_on="2026-04-01",
        ends_on="2026-04-03",
        fee_cents=40_000,
        deposit_cents=100_000,
    )
    assert hire["status"] == "booked"
    with pytest.raises(ConflictError) as exc:
        flying.add_hire(
            conn,
            ACTOR,
            code="h2",
            asset_kind="system",
            asset_code="WINCH1",
            hirer="Other Theatre",
            starts_on="2026-04-03",
            ends_on="2026-04-05",
        )
    assert exc.value.code == "flying_hire_overlap"
    # Back-to-back after the return date is fine.
    flying.add_hire(
        conn,
        ACTOR,
        code="h2",
        asset_kind="system",
        asset_code="WINCH1",
        hirer="Other Theatre",
        starts_on="2026-04-04",
        ends_on="2026-04-05",
        fee_cents=20_000,
    )
    with pytest.raises(StateError) as exc:
        flying.hire_return(conn, ACTOR, "H1", condition_in="good")
    assert exc.value.code == "flying_hire_not_out"
    flying.hire_out(conn, ACTOR, "H1")
    with pytest.raises(StateError) as exc:
        flying.hire_cancel(conn, ACTOR, "H1")
    assert exc.value.code == "flying_hire_not_booked"
    returned = flying.hire_return(conn, ACTOR, "H1", condition_in="worn")
    assert returned["status"] == "returned"
    assert returned["incident_code"] is None
    cancelled = flying.hire_cancel(conn, ACTOR, "H2")
    assert cancelled["status"] == "cancelled"
    assert [h["code"] for h in flying.list_hires(conn, status="returned")] == ["H1"]


def test_hire_refusals_and_damaged_returns(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    with pytest.raises(ValidationError) as exc:
        flying.add_hire(
            conn,
            ACTOR,
            code="h0",
            asset_kind="system",
            asset_code="WINCH1",
            hirer="Rival",
            starts_on="2026-04-03",
            ends_on="2026-04-01",
        )
    assert exc.value.code == "hire_window"
    flying.retire_system(conn, ACTOR, "WINCH1")
    with pytest.raises(StateError) as exc:
        flying.add_hire(
            conn,
            ACTOR,
            code="h0",
            asset_kind="system",
            asset_code="WINCH1",
            hirer="Rival",
            starts_on="2026-04-01",
            ends_on="2026-04-02",
        )
    assert exc.value.code == "flying_asset_not_active"
    # Damaged hardware return: incident, quarantine, approval drop.
    flying.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="hardware",
        asset_code="SHAK1",
        hirer="Rival Theatre",
        starts_on="2026-02-01",
        ends_on="2026-02-25",
        fee_cents=5000,
    )
    out = flying.hire_out(conn, ACTOR, "H1")
    assert out["plots_unapproved"] == ["PLOT1"]
    returned = flying.hire_return(conn, ACTOR, "H1", condition_in="damaged")
    assert returned["incident_code"] == "INC-H1"
    incident = flying.list_incidents(conn)[0]
    assert incident["severity"] == "medium"
    assert incident["asset_code"] == "SHAK1"
    assert incident["reported_by"] == ACTOR
    assert flying.get_hardware(conn, "SHAK1", as_of="2026-03-01")["status"] == "quarantined"
    # Damaged system return goes to maintenance instead.
    flying.add_hire(
        conn,
        ACTOR,
        code="h2",
        asset_kind="system",
        asset_code="TRACK1",
        hirer="Rival Theatre",
        starts_on="2026-02-01",
        ends_on="2026-02-25",
    )
    flying.hire_out(conn, ACTOR, "H2")
    returned = flying.hire_return(conn, ACTOR, "H2", condition_in="damaged")
    assert returned["incident_code"] == "INC-H2"
    assert flying.get_system(conn, "TRACK1")["status"] == "maintenance"


def test_readiness_asset_on_hire_blocks(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    flying.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="system",
        asset_code="TRACK1",
        hirer="Rival Theatre",
        starts_on="2026-02-25",
        ends_on="2026-03-05",
    )
    # Booked but not out does not block; out over the day does.
    assert flying.readiness(conn, "PLOT1", as_of="2026-03-01")["ready"] is True
    flying.hire_out(conn, ACTOR, "H1")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    assert "system_on_hire" in [b["code"] for b in gate["blockers"]]
    assert flying.readiness(conn, "PLOT1", as_of="2026-03-06")["ready"] is True


# ------------------------------------------------------------------- reports


def test_readiness_inspection_and_life_gates(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    plot(conn)
    cast(conn)
    cues(conn)
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    # Inspections run to 2022-12-01: due-soon warnings in November,
    # blockers in December. Fit checks are refreshed to stay clear.
    flying.record_fit_check(
        conn,
        ACTOR,
        "PLOT1",
        "PETE",
        fit_checked_on="2026-11-01",
        fit_result="pass",
        fit_checked_by="Mia Rigger",
    )
    november = flying.readiness(conn, "PLOT1", as_of="2026-11-15")
    warning_codes = [w["code"] for w in november["warnings"]]
    assert "system_inspection_due_soon" in warning_codes
    assert "hardware_inspection_expiring" in warning_codes
    december = flying.readiness(conn, "PLOT1", as_of="2026-12-02")
    blocker_codes = [b["code"] for b in december["blockers"]]
    assert "system_inspection_overdue" in blocker_codes
    assert "hardware_inspection_expired" in blocker_codes
    report = flying.inspection_report(conn, as_of="2026-12-02")
    assert report["attention_count"] == 6  # 2 systems + 4 components
    assert report["due_soon_count"] == 0
    soon = flying.inspection_report(conn, as_of="2026-11-15", within_days=30)
    assert soon["attention_count"] == 0
    assert soon["due_soon_count"] == 6
    life = flying.harness_life_report(conn, as_of="2026-03-01")
    assert life["harness_count"] == 2
    assert life["attention_count"] == 0
    assert life["harnesses"][0]["code"] == "HARN1"  # most life used first
    assert life["harnesses"][0]["cycles_remaining"] == 4900


def test_readiness_warnings(conn: sqlite3.Connection) -> None:
    house(conn)
    fleet(conn)
    # Ben operates; his ticket expires 2022-03-20, inside 30 days.
    plot(conn, operator_code="BEN")
    cast(conn)
    # Peak 2.60 m/s is over 80% of the track's 3.00 maximum and
    # the 12 m / 6 s average (2.00) is over 80% of... no: 2.00 is
    # 77% of 2.60, so only the system-speed warning fires there.
    flying.add_cue(
        conn,
        ACTOR,
        plot_code="PLOT1",
        person_code="PETE",
        system_code="TRACK1",
        sequence=1,
        description="Fast entrance",
        travel_m_x10=120,
        height_m_x10=80,
        peak_speed_m_s_x100=260,
        ramp_seconds_x10=20,
        duration_seconds=6,
    )
    signoffs(conn)
    flying.assess_plot(conn, ACTOR, "PLOT1", as_of="2026-03-01")
    gate = flying.readiness(conn, "PLOT1", as_of="2026-03-01")
    warning_codes = [w["code"] for w in gate["warnings"]]
    assert "operator_certification_expiring" in warning_codes
    assert "speed_near_system_max" in warning_codes
    assert gate["ready"] is True
    # After Ben's ticket lapses the same plot blocks.
    lapsed = flying.readiness(conn, "PLOT1", as_of="2026-03-21")
    assert "operator_expired" in [b["code"] for b in lapsed["blockers"]]


def test_digest_numbers(conn: sqlite3.Connection) -> None:
    perfs = house(conn)
    fleet(conn)
    plot(conn)
    approved(conn)
    flying.record_flights(
        conn,
        ACTOR,
        code="fl1",
        plot_code="PLOT1",
        performance_id=perfs["evening"],
        flights_count=2,
        operator_fee_cents=25_000,
        recorded_on="2026-03-02",
    )
    flying.add_maintenance(
        conn,
        ACTOR,
        code="fix1",
        asset_kind="system",
        asset_code="WINCH1",
        kind="winch_service",
        scheduled_on="2026-02-20",
    )
    flying.start_maintenance(conn, ACTOR, "FIX1")
    flying.complete_maintenance(conn, ACTOR, "FIX1", completed_on="2026-02-21", cost_cents=12_500)
    flying.add_incident(
        conn,
        ACTOR,
        code="inc1",
        asset_kind="hardware",
        asset_code="SWIV1",
        severity="high",
        description="Swivel gritty under load",
    )
    flying.add_hire(
        conn,
        ACTOR,
        code="h1",
        asset_kind="system",
        asset_code="WINCH1",
        hirer="Rival Theatre",
        starts_on="2026-02-20",
        ends_on="2026-02-25",
        fee_cents=40_000,
        deposit_cents=100_000,
    )
    flying.hire_out(conn, ACTOR, "H1")
    digest = flying.digest(conn, as_of="2026-03-01")
    # Fleet: 500000 + 350000 systems, 45000 + 45000 + 8000 + 12000
    # hardware = 960000 cents live.
    assert digest["fleet_value_cents"] == 960_000
    assert digest["fleet_count"] == 6
    assert digest["value_quarantined_cents"] == 12_000
    assert digest["asset_counts"]["system"]["active"] == 2
    assert digest["asset_counts"]["hardware"]["quarantined"] == 1
    assert digest["plot_counts"]["approved"] == 1
    assert digest["maintenance_spend_cents"] == 12_500
    assert digest["maintenance_by_asset_kind_cents"]["system"] == 12_500
    assert digest["flights_count"] == 2
    assert digest["flight_fee_cents"] == 25_000
    assert digest["open_incidents_by_severity"]["high"] == 1
    # Ben expires 2022-03-20, inside 30 days of 2022-03-01.
    assert digest["expiring_certification_count"] == 1
    assert digest["expiring_certifications"][0]["code"] == "OP-BEN"
    assert digest["expired_certification_count"] == 0
    assert digest["inspection_attention_count"] == 0
    assert digest["harness_attention_count"] == 0
    assert digest["overloaded_cue_count"] == 0
    # Winch hire out past 2022-02-25: 4 days overdue on 03-01.
    assert digest["hires_out_count"] == 1
    assert digest["overdue_hire_count"] == 1
    assert digest["overdue_hires"][0]["days_overdue"] == 4
    assert digest["live_hire_fee_cents"] == 40_000
    assert digest["live_hire_deposit_cents"] == 100_000
    assert digest["plots_not_ready_count"] == 0
    assert digest["attention_count"] == 1  # the overdue hire


def test_digest_quiet_house(conn: sqlite3.Connection) -> None:
    house(conn)
    digest = flying.digest(conn, as_of="2026-03-01")
    assert digest["fleet_value_cents"] == 0
    assert digest["fleet_count"] == 0
    assert digest["plot_counts"] == {
        "draft": 0,
        "risk_assessed": 0,
        "approved": 0,
        "retired": 0,
    }
    assert digest["maintenance_spend_cents"] == 0
    assert digest["flights_count"] == 0
    assert digest["open_incident_count"] == 0
    assert digest["plots_not_ready_count"] == 0
    assert digest["attention_count"] == 0


# ------------------------------------------------------- migration / export


def test_migration_from_schema_89(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    raw = sqlite3.connect(path, isolation_level=None)
    for number, script in MIGRATIONS:
        if number > 89:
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
        assert current_version(conn) == SCHEMA_VERSION >= 90
        tables = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            ).fetchall()
        }
        assert set(FLYING_TABLES) <= tables
        assert conn.execute("SELECT code FROM venues").fetchone()["code"] == "GRAND"
    finally:
        conn.close()


def test_portability_tables(conn: sqlite3.Connection) -> None:
    assert set(FLYING_TABLES) <= set(portability.EXPORT_TABLES)


# ----------------------------------------------------------------------- CLI


def test_cli_round_trip(run: Callable[..., int], capsys: pytest.CaptureFixture[str]) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet", "--runtime-minutes", "120") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    for code, name in (
        ("ada", "Ada Operator"),
        ("mia", "Mia Rigger"),
        ("pete", "Pete Flyer"),
    ):
        assert run("person", "add", code, name, f"{code}@example.com") == 0
    assert run("performance", "add", "HAMLET", "GRAND", "MAIN", "2026-03-02T19:30") == 0
    assert (
        run("flying", "operator-add", "op-ada", "ada", "operator", "2026-01-01", "2027-01-01") == 0
    )
    assert run("flying", "operator-add", "rg-mia", "mia", "rigger", "2026-01-01", "2027-01-01") == 0
    assert (
        run(
            "flying",
            "system-add",
            "track1",
            "Main Track",
            "track",
            "10000",
            "300",
            "2026-12-01",
            "--track-length-m-x10",
            "200",
            "--purchase-cost",
            "5000.00",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "hardware-add",
            "harn1",
            "H-001",
            "harness",
            "6000",
            "2024-01-15",
            "2026-12-01",
            "--cycles-used",
            "100",
            "--size-label",
            "M",
            "--purchase-cost",
            "450.00",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "hardware-add",
            "shak1",
            "S-001",
            "shackle",
            "7500",
            "2024-06-01",
            "2026-12-01",
            "--purchase-cost",
            "80.00",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "plot-add",
            "plot1",
            "hamlet",
            "Ghost Flight",
            "--operator",
            "ada",
            "--rigger",
            "mia",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "performer-add",
            "plot1",
            "pete",
            "harn1",
            "750",
            "2026-02-20",
            "Mia Rigger",
            "--costume-allowance-kg-x10",
            "50",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "cue-add",
            "plot1",
            "pete",
            "track1",
            "1",
            "Ghost entrance",
            "120",
            "80",
            "200",
            "10",
        )
        == 0
    )
    assert run("flying", "cue-rig", "plot1", "1", "shak1") == 0
    for code, stage, height in (
        ("sg-ground", "ground", "0"),
        ("sg-low", "low", "15"),
        ("sg-full", "full", "80"),
    ):
        assert (
            run(
                "flying",
                "signoff-add",
                code,
                "plot1",
                "pete",
                stage,
                "pass",
                height,
                "2026-02-25",
                "ada",
            )
            == 0
        )
    assert run("flying", "plot-assess", "plot1", "2026-03-01") == 0
    assert run("flying", "readiness", "plot1", "2026-03-01") == 0
    # The actor is Sam Stage, not the operator: approval goes through.
    assert run("flying", "plot-approve", "plot1", "2026-03-01") == 0
    assert run("flying", "performance-readiness", "plot1", "1") == 1  # no checks yet
    for kind in flying.CHECK_KINDS:
        assert (
            run(
                "flying",
                "check-add",
                f"chk-{kind}",
                "plot1",
                kind,
                "pass",
                "2026-03-02T18:00",
                "Mia Rigger",
                "--performance",
                "1",
            )
            == 0
        )
    assert run("flying", "performance-readiness", "plot1", "1") == 0
    assert (
        run(
            "flying",
            "flights-add",
            "fl1",
            "plot1",
            "1",
            "2026-03-02",
            "--flights-count",
            "2",
            "--operator-fee",
            "250.00",
        )
        == 0
    )
    assert run("flying", "load-report", "--plot", "plot1") == 0
    assert run("flying", "inspection-report", "2026-03-01") == 0
    assert run("flying", "inspection-report", "2026-12-02") == 1  # overdue
    assert run("flying", "harness-life", "2026-03-01") == 0
    assert run("flying", "flight-report", "--production", "hamlet") == 0
    assert run("flying", "digest", "2026-03-01") == 0
    capsys.readouterr()
    assert run("--json", "flying", "plot-show", "plot1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "approved"
    assert payload["cue_count"] == 1
    assert payload["peak_dynamic_load_kg_x10"] == 963
    assert payload["peak_utilisation_bp"] == 8025
    assert payload["flights_count"] == 2
    assert run("--json", "flying", "hardware-show", "harn1", "--as-of", "2026-03-02") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["cycles_used"] == 102
    assert payload["retires_on"] == "2034-01-15"
    assert run("--json", "flying", "readiness", "plot1", "2026-03-01") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["ready"] is True
    assert payload["cues"][0]["weakest_link"] == "harness HARN1"
    for argv in (
        ("flying", "systems"),
        ("flying", "hardware"),
        ("flying", "operators"),
        ("flying", "plots"),
        ("flying", "performers", "--plot", "plot1"),
        ("flying", "cues", "--plot", "plot1"),
        ("flying", "signoffs", "--plot", "plot1"),
        ("flying", "checks", "--plot", "plot1"),
        ("flying", "flights", "--plot", "plot1"),
        ("flying", "incidents"),
        ("flying", "maintenance"),
        ("flying", "hires"),
        ("flying", "system-show", "track1"),
    ):
        assert run(*argv) == 0, argv
    assert run("flying", "plot-show", "nope") == 1
    assert (
        run(
            "flying",
            "system-add",
            "x",
            "X",
            "track",
            "0",
            "200",
            "2026-12-01",
            "--track-length-m-x10",
            "100",
        )
        == 2
    )


def test_cli_incident_hire_and_cancel_paths(
    run: Callable[..., int], capsys: pytest.CaptureFixture[str]
) -> None:
    assert run("venue", "add", "grand", "Grand Theatre") == 0
    assert run("stage", "add", "GRAND", "main", "Main Stage") == 0
    assert run("production", "add", "hamlet", "Hamlet") == 0
    assert run("production", "status", "HAMLET", "approved") == 0
    assert run("person", "add", "ada", "Ada Operator", "ada@example.com") == 0
    assert run("person", "add", "pete", "Pete Flyer", "pete@example.com") == 0
    assert (
        run(
            "flying",
            "system-add",
            "track1",
            "Main Track",
            "track",
            "10000",
            "300",
            "2026-12-01",
            "--track-length-m-x10",
            "200",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "hardware-add",
            "harn1",
            "H-001",
            "harness",
            "6000",
            "2024-01-15",
            "2026-12-01",
            "--size-label",
            "M",
        )
        == 0
    )
    assert run("flying", "plot-add", "plot1", "hamlet", "Ghost Flight") == 0
    assert (
        run(
            "flying",
            "hire-add",
            "h1",
            "hardware",
            "harn1",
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
    assert run("flying", "hire-out", "h1") == 0
    assert run("flying", "hire-return", "h1", "damaged") == 0
    capsys.readouterr()
    assert run("--json", "flying", "incidents") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["code"] == "INC-H1"
    assert payload[0]["severity"] == "medium"
    assert payload[0]["asset_code"] == "HARN1"
    assert run("--json", "flying", "hardware-show", "harn1") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "quarantined"
    assert run("flying", "incident-review", "inc-h1") == 0
    # Sam Stage reported it (the actor); Ada resolves.
    assert run("flying", "incident-resolve", "inc-h1", "Webbing replaced") == 1
    assert (
        run(
            "flying",
            "incident-resolve",
            "inc-h1",
            "Webbing replaced",
            "--resolved-by",
            "Ada Operator",
        )
        == 0
    )
    assert run("flying", "hardware-release", "harn1", "2026-04-03") == 0
    assert (
        run(
            "flying",
            "maintenance-add",
            "fix1",
            "system",
            "track1",
            "repair",
            "2026-04-05",
        )
        == 0
    )
    assert run("flying", "maintenance-start", "fix1") == 0
    assert (
        run(
            "flying",
            "maintenance-complete",
            "fix1",
            "2026-04-06",
            "--cost",
            "125.00",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "maintenance-add",
            "insp1",
            "hardware",
            "harn1",
            "inspection",
            "2026-04-07",
        )
        == 0
    )
    assert run("flying", "maintenance-cancel", "insp1") == 0
    assert (
        run("flying", "operator-add", "op-ada", "ada", "operator", "2026-01-01", "2027-01-01") == 0
    )
    assert run("flying", "operator-suspend", "op-ada") == 0
    assert run("flying", "operator-reactivate", "op-ada", "2026-03-01") == 0
    assert run("flying", "plot-crew", "plot1", "operator", "ada", "--as-of", "2026-03-01") == 0
    assert (
        run(
            "flying",
            "performer-add",
            "plot1",
            "pete",
            "harn1",
            "750",
            "2026-02-20",
            "Ada Operator",
        )
        == 0
    )
    assert (
        run(
            "flying",
            "fit-check",
            "plot1",
            "pete",
            "2026-02-27",
            "pass",
            "Ada Operator",
            "--weight-kg-x10",
            "760",
        )
        == 0
    )
    assert run("flying", "performer-withdraw", "plot1", "pete") == 0
    assert run("flying", "plot-retire", "plot1") == 0
    assert run("flying", "hardware-retire", "harn1") == 0
    assert run("flying", "system-retire", "track1") == 0
    capsys.readouterr()
    assert run("--json", "flying", "systems") == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload[0]["status"] == "retired"


def test_list_systems_batched_matches_single_views(conn: sqlite3.Connection) -> None:
    """list_systems aggregates in bulk; views equal get_system's."""
    house(conn)
    fleet(conn)
    flying.add_system(
        conn,
        ACTOR,
        code="drum1",
        name="Revolve Drum",
        kind="drum",
        drum_diameter_mm=400,
        rated_capacity_kg_x10=6000,
        max_speed_m_s_x100=150,
        inspection_due_on="2026-09-01",
    )
    ids = {
        str(row[0]): int(row[1])
        for row in conn.execute("SELECT code, id FROM flying_systems").fetchall()
    }
    production_id = conn.execute("SELECT id FROM productions WHERE code = 'HAMLET'").fetchone()[0]
    person_id = conn.execute("SELECT id FROM people WHERE code = 'PETE'").fetchone()[0]
    harness_id = conn.execute("SELECT id FROM flying_hardware WHERE code = 'HARN1'").fetchone()[0]
    # Maintenance: several kinds done, plus scheduled work that the
    # totals must ignore, spread unevenly across the systems.
    for code, system, kind, status, cost in (
        ("M1", "TRACK1", "inspection", "done", 10_000),
        ("M2", "TRACK1", "repair", "done", 25_000),
        ("M3", "TRACK1", "repair", "done", 5_000),
        ("M4", "TRACK1", "track_service", "scheduled", 99_000),
        ("M5", "WINCH1", "winch_service", "done", 7_500),
    ):
        conn.execute(
            "INSERT INTO flying_maintenance (code, system_id, kind, status,"
            " scheduled_on, completed_on, cost_cents) VALUES (?, ?, ?, ?,"
            " '2026-02-01', ?, ?)",
            (code, ids[system], kind, status, "2026-02-02" if status == "done" else None, cost),
        )
    # Incidents: open and under review count, resolved do not.
    for code, system, status in (
        ("I1", "TRACK1", "open"),
        ("I2", "TRACK1", "under_review"),
        ("I3", "TRACK1", "resolved"),
        ("I4", "DRUM1", "open"),
    ):
        conn.execute(
            "INSERT INTO flying_incidents (code, system_id, reported_by, severity,"
            " description, status, resolution, resolved_by)"
            " VALUES (?, ?, 'Ada', 'low', 'noted', ?, ?, ?)",
            (
                code,
                ids[system],
                status,
                "fixed" if status == "resolved" else "",
                "Ben" if status == "resolved" else "",
            ),
        )
    # Cues across two plots, unevenly spread; DRUM1 gets none.
    plot_ids = []
    for code in ("PLOT1", "PLOT2"):
        cursor = conn.execute(
            "INSERT INTO flying_plots (code, production_id, title) VALUES (?, ?, ?)",
            (code, production_id, code.title()),
        )
        plot_ids.append(int(cursor.lastrowid or 0))
    performer_ids = []
    for plot_id in plot_ids:
        cursor = conn.execute(
            "INSERT INTO flying_performers (plot_id, person_id, harness_id,"
            " weight_kg_x10, fit_checked_on, fit_checked_by)"
            " VALUES (?, ?, ?, 700, '2026-02-01', 'Ada')",
            (plot_id, person_id, harness_id),
        )
        performer_ids.append(int(cursor.lastrowid or 0))
    for plot_id, performer_id, system, sequence in (
        (plot_ids[0], performer_ids[0], "TRACK1", 1),
        (plot_ids[0], performer_ids[0], "TRACK1", 2),
        (plot_ids[1], performer_ids[1], "TRACK1", 1),
        (plot_ids[1], performer_ids[1], "WINCH1", 2),
    ):
        conn.execute(
            "INSERT INTO flying_cues (plot_id, performer_id, system_id, sequence,"
            " description, height_m_x10, peak_speed_m_s_x100, duration_seconds)"
            " VALUES (?, ?, ?, ?, 'flight', 30, 100, 10)",
            (plot_id, performer_id, ids[system], sequence),
        )

    listed = flying.list_systems(conn)
    assert listed == [flying.get_system(conn, str(view["code"])) for view in listed]
    assert flying.list_systems(conn, kind="track") == [flying.get_system(conn, "TRACK1")]

    # Query count stays bounded as the fleet grows (no N+1).
    def counted_selects() -> int:
        statements: list[str] = []
        conn.set_trace_callback(statements.append)
        try:
            flying.list_systems(conn)
        finally:
            conn.set_trace_callback(None)
        return sum(1 for sql in statements if sql.lstrip().upper().startswith("SELECT"))

    before = counted_selects()
    for number in range(5):
        flying.add_system(
            conn,
            ACTOR,
            code=f"spare{number}",
            name=f"Spare {number}",
            kind="manual_winch",
            drum_diameter_mm=200,
            rated_capacity_kg_x10=4000,
            max_speed_m_s_x100=100,
            inspection_due_on="2026-12-01",
        )
    assert counted_selects() == before <= 4
